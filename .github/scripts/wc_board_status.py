#!/usr/bin/env python3
"""Daily board status: one issue, rewritten in place (board reset of
2026-10-01).

WHY THIS EXISTS
---------------
At the reset the owner could not tell from the board how far along any
spec was: 80+ open issues, most of them the pipeline's own findings. The
Roadmap issue holds the plan, but it is edited by hand and drifts. This
renders the board as it actually is: what waits on the owner, what the
pipeline is working on, the maintenance backlog's size, the open signals,
main's CI and the last release. A daily job (board-status.yml) writes it
into ONE issue and rewrites that issue in place.

No agent. `snapshot()` reads the board with `gh api`. `render()` is a pure
function of that snapshot, which verify-board-status.py drives from
fixtures. `publish()` edits the one open issue that carries MARKER and was
opened by a bot, creating it on the first run.

    python3 wc_board_status.py publish        # the workflow's only call
    python3 wc_board_status.py render FILE    # print the body for a snapshot
"""
import base64
import datetime
import json
import os
import subprocess
import sys
import tempfile

MARKER = "<!-- wing-commander-board-status -->"
TITLE = "Board status"
TRACKING_LABEL = "disposition:tracking"
AUTO_RELEASE_FAILED_LABEL = "auto-release:failed"
AUTO_UPDATE_TRACKING_LABEL = "auto-update:tracking"
LINT_WORKFLOW = "lint-workflows.yml"
TITLE_LIMIT = 80
# A held backlog line whose newest loop marker is older than this is listed
# as stuck. The loop runs hourly; the margin covers an implement cycle, during
# which it stands down.
STUCK_LINE_HOURS = 12
# The share of board_backlog_edit.BODY_LIMIT_BYTES past which the backlog's
# size is listed, while finished lines can still be moved out calmly.
BACKLOG_BYTES_WARN_SHARE = 0.8
# A watching report whose last good build is older than this is listed as
# stopped; one bad night is not.
REPORT_STOPPED_DAYS = 2

# Lifecycle stages the pipeline works without the owner. The rest are
# decided per item in lifecycle_wait().
PIPELINE_STAGES = {"stage:tasks": "tasks", "stage:implement": "implement"}


def _labels(item):
    return set(item.get("labels") or [])


def _spec_label(labels):
    for name in sorted(labels):
        if name.startswith("spec:"):
            return name
    return ""


# Pipeline order. A stage label is added before the previous one is
# removed, and stage:stalled is added beside the stage it stopped in, so an
# issue can carry two: stalled wins, then the furthest stage.
STAGE_ORDER = ("stage:spec", "stage:clarify", "stage:plan", "stage:tasks",
               "stage:implement", "stage:review", "stage:done")


def _stage(labels):
    if "stage:stalled" in labels:
        return "stage:stalled"
    known = [name for name in STAGE_ORDER if name in labels]
    if known:
        return known[-1]
    for name in sorted(labels):
        if name.startswith("stage:"):
            return name
    return ""


def _days(now, stamp):
    if not stamp:
        return ""
    then = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    return "{0}d".format(max(0, (now - then).days))


def _title(text):
    # Titles are often agent-written. One code span with its backticks
    # removed renders no mention, link, HTML or table pipe, and a quoted
    # marker is broken so publish() can't mistake it for the status issue.
    text = " ".join(str(text).replace("`", "'").replace("<!--", "<! --").split())
    if len(text) > TITLE_LIMIT:
        text = text[:TITLE_LIMIT - 3].rstrip() + "..."
    return "`{0}`".format(text.replace("|", "/")) if text else "`(untitled)`"


def _switch_on(value):
    """The one switch rule (owner decision 2026-11-27, on the Roadmap issue:
    all switches work the same way): on when the value equals "true"
    compared case-insensitively, with no trimming. That is GitHub's own
    `vars.X == 'true'`, which most switches are read by, so "True" and
    "TRUE" are on and "true ", " true", "yes" and "1" are off. The
    watch-guard composite, wc_feature_health.collect and Board status read
    switches through this; verify-board-status.py runs every reader against
    it."""
    return str(value or "").lower() == "true"


def switch_set(switches, key):
    """Whether switch `key` is on, by the one switch rule."""
    return _switch_on((switches or {}).get(key))


def lifecycle_wait(issue, prs, switches):
    """-> (who, what): who is "owner" or "pipeline"."""
    labels = _labels(issue)
    stage = _stage(labels)
    linked = [p for p in prs if _spec_label(labels) and _spec_label(labels) in _labels(p)]
    pr_ref = ", ".join("#{0}".format(p["number"]) for p in linked)
    notes = []
    if "rebase:blocked" in labels:
        notes.append("rebase blocked")
    if stage == "stage:stalled" or "board:stalled" in labels:
        who, what = "owner", "stalled: re-admit it or close it"
    elif stage == "stage:clarify":
        if issue.get("last_comment_by_bot"):
            who, what = "owner", "answer the clarify questions"
        else:
            who, what = "pipeline", "clarify is folding your answers"
    elif stage in ("stage:spec", "stage:plan"):
        kind = stage.split(":", 1)[1]
        if linked:
            who, what = "owner", "review and merge the {0} PR ({1})".format(kind, pr_ref)
        else:
            who, what = "pipeline", "drafting the {0}".format(kind)
    elif stage == "stage:tasks" and linked and switches.get("tasks_review") == "pr":
        who, what = "owner", "review and merge the tasks PR ({0})".format(pr_ref)
    elif stage in PIPELINE_STAGES:
        who, what = "pipeline", PIPELINE_STAGES[stage]
    elif stage == "stage:review":
        gate_merges = (switch_set(switches, "lifecycle_auto_merge")
                       and not switch_set(switches, "review_gate_paused"))
        if gate_merges:
            who, what = "pipeline", "final PR {0} with the lifecycle review gate".format(pr_ref or "(none open)")
        else:
            who, what = "owner", "review and merge the final PR ({0})".format(pr_ref or "none open")
    elif stage == "stage:done":
        # Every issue here is open, and cleanup.yml adds stage:done before
        # its close (#889), so an open one at stage:done is a teardown whose
        # close failed: nothing re-drives it, so it waits on the owner.
        who, what = "owner", "teardown incomplete: re-run its cleanup run or close it"
    elif stage == "":
        who, what = "pipeline", "intake"
    else:
        who, what = "pipeline", stage.split(":", 1)[1]
    if notes:
        who = "owner"
        what = "{0} ({1})".format(what, ", ".join(notes))
    return who, what


def bump_pr_for(issue, prs, bot_login=""):
    """The open Spec Kit version-bump PR that closes this `auto-update:tracking`
    issue, or None: the App's PR whose body carries the auto-update stage's
    version-bump marker and `Closes #<issue>` (board_merge's BUMP_BODY_MARKER
    and BUMP_ISSUE_RE, their one home). Only the owner merges it (owner
    decision, 2026-12-03), so it waits on the owner. The author must be the
    App itself (`bot_login`, board_item_marker.is_loop_marker_author, the one
    author predicate), not any Bot-typed account that copied the public
    marker (the shared reviewer's F1-1 on #1484); with no `bot_login` nothing
    matches."""
    _scripts_on_path()
    import board_merge
    from board_item_marker import is_loop_marker_author
    for pr in sorted(prs, key=lambda p: p["number"]):
        body = pr.get("body") or ""
        closes = board_merge.BUMP_ISSUE_RE.search(body)
        author = {"user": {"type": pr.get("user_type"), "login": pr.get("user_login")}}
        if (is_loop_marker_author(author, bot_login) and board_merge.BUMP_BODY_MARKER in body
                and closes and int(closes.group(1)) == issue["number"]):
            return pr
    return None


def stopped_reports(snap, now):
    """[(name, workflow, last good build's day or None, what to say of it)]
    of the watching reports that no longer build. Feature health calls out the other two, but
    not itself: from 2026-12-07 it did not build and its notice sat at the
    end of this report, unread (#889). A paused report, one never run, and
    one whose history could not be read are not listed."""
    out = []
    for key, name, workflow in (("feature_health", "feature health", FEATURE_HEALTH_WORKFLOW),
                                ("proof_list", "proof list", PROOF_LIST_WORKFLOW),
                                ("merge_evidence", "merge evidence audit", MERGE_EVIDENCE_WORKFLOW)):
        entry = snap.get(key) or {}
        if entry.get("status") not in ("failed", "stale", "unreadable"):
            continue
        last = entry.get("last_good_at") or ""
        try:
            at = datetime.datetime.strptime(last[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            # section_snapshot()'s own words: no good build in all it read,
            # or none in the workflow's whole history.
            if last == "never":
                out.append((name, workflow, None, "no run of it has built the report"))
            elif last.startswith("not found"):
                out.append((name, workflow, None, last.replace("not found", "no good build", 1)))
            continue
        if now - at > datetime.timedelta(days=REPORT_STOPPED_DAYS):
            out.append((name, workflow, last[:10], "its last good build was {0}".format(last[:10])))
    return out


def line_handed_off(line):
    """True when the loop left the ready PR of `line` (a current_lines() row)
    for a person to merge. The line has let go of the board."""
    _scripts_on_path()
    from board_eligibility import AWAITING_MERGE_STEP, HANDED_OVER_STEP
    return line.get("last_step") in (AWAITING_MERGE_STEP, HANDED_OVER_STEP)


def _handoff_steps():
    _scripts_on_path()
    from board_eligibility import AWAITING_MERGE_STEP, HANDED_OVER_STEP
    return (AWAITING_MERGE_STEP, HANDED_OVER_STEP)


def _board_marker_of(comments, bot_login):
    """The loop's newest issue-path board marker in `comments`, or None."""
    _scripts_on_path()
    from board_item_marker import read_marker_with_timestamp
    found = read_marker_with_timestamp(comments, bot_login)
    return found[1] if found else None


def line_awaits_merge(line, prs):
    """True when line_handed_off() and that PR is still one of the open
    `prs`. Once it is merged or closed the marker stays until the loop's next
    tick, and nothing is left for a person to merge."""
    return line_handed_off(line) and line.get("last_pr") in [p["number"] for p in prs]


def line_stuck(line, now):
    """True when the board loop holds `line` (a current_lines() row) and wrote
    no marker for it in STUCK_LINE_HOURS. A line_handed_off() line is
    not stuck, however long the merge takes; nor is a line with no readable
    marker time."""
    if line_handed_off(line):
        return False
    try:
        at = datetime.datetime.strptime((line.get("last_step_at") or "")[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return now - at > datetime.timedelta(hours=STUCK_LINE_HOURS)


def classify(snap):
    """-> dict of the rendered sections' rows, so fixtures can assert on
    the decision separately from the markdown."""
    now = datetime.datetime.strptime(snap["now"], "%Y-%m-%dT%H:%M:%SZ")
    switches = snap.get("switches") or {}
    prs = snap.get("prs") or []
    owner, pipeline, signals = [], [], {}
    for issue in sorted(snap.get("issues") or [], key=lambda i: i["number"]):
        labels = _labels(issue)
        ref = "#{0} {1}".format(issue["number"], _title(issue.get("title", "")))
        age = _days(now, issue.get("created_at"))
        if TRACKING_LABEL in labels:
            continue
        if "spec-request" in labels:
            spec = _spec_label(labels)
            if spec:
                ref = "#{0} spec {1}".format(issue["number"], spec.split(":", 1)[1].split("-", 1)[0])
            who, what = lifecycle_wait(issue, prs, switches)
            (owner if who == "owner" else pipeline).append((ref, what, age))
        elif issue.get("awaiting_merge_pr") in [p["number"] for p in prs]:
            # An issue's own fix PR the loop left ready for a person: the
            # issue-path twin of line_awaits_merge() (found by the code
            # review of #1664). Without it the merge was never asked for.
            owner.append((ref, "merge or close PR #{0}: the board loop is done with it and leaves the merge "
                               "to you".format(issue["awaiting_merge_pr"]), age))
        elif AUTO_UPDATE_TRACKING_LABEL in labels and bump_pr_for(issue, prs, snap.get("bot_login") or ""):
            # The board loop never merges a Spec Kit bump PR, whatever its
            # merge switch says: the owner does (board_merge.MERGE_CLASSES).
            owner.append((ref, "review and merge the Spec Kit bump PR (#{0}); the board loop never "
                               "merges it".format(bump_pr_for(issue, prs, snap.get("bot_login") or "")["number"]),
                          age))
        elif AUTO_RELEASE_FAILED_LABEL in labels:
            # The board loop never acts on it (board_eligibility.
            # SELF_MANAGED_LABELS; verify-board-status.py holds the label
            # there), so nothing but the owner fixes its cause. auto-release
            # closes it only once every mode its record names has passed
            # (_shared/auto-release-outstanding-modes.sh). Checked before
            # spec-proposal and board:stalled: "close it" would erase the
            # open failure, and releasing a board:stalled hold changes
            # nothing while the loop excludes the label anyway. While
            # WING_COMMANDER_AUTO_RELEASE_PAUSED is on auto-release.yml's
            # detect job never runs, so nothing closes it until unpaused.
            what = "fix the release failure; auto-release closes this once every mode it records has passed"
            if switch_set(switches, "auto_release_paused"):
                what += " -- but auto-release is paused, so it cannot close this until the pause is lifted"
            owner.append((ref, what, age))
        elif "spec-proposal" in labels:
            owner.append((ref, "promote it with `spec-request`, or close it", age))
        elif "board:stalled" in labels:
            owner.append((ref, "held for a maintainer (`board:stalled`)", age))
        else:
            names = sorted(labels)
            family = "unlabelled"
            if names:
                family = "found-by:*" if names[0].startswith("found-by:") else names[0]
            signals.setdefault(family, []).append(issue["number"])
    # specs/149 FR-008: a backlog line waiting on the owner's one-decision
    # answer is listed with its id and a link to the question; once answered
    # or withdrawn its token is no longer `asked`, so it drops off.
    maintenance = snap.get("maintenance") or {}
    for asked in maintenance.get("asked") or []:
        owner.append(("backlog line `{0}` on #{1}: {2}".format(
            asked["id"], maintenance.get("number"), _title(asked.get("text", ""))),
            "answer its one-decision question ([question]({0}))".format(asked.get("question_url", "")),
            _days(now, asked.get("asked_at")) if asked.get("asked_at") else "-"))
    # #889: from 2026-12-22 the loop held one merged line for three days, every
    # run green, while this report said it was "working" it. A paused loop
    # makes no progress on purpose, though a PR it left ready still waits.
    for line in maintenance.get("current") or []:
        if line_awaits_merge(line, prs):
            owner.append(("backlog line `{0}` on #{1}: {2}".format(
                line["id"], maintenance.get("number"), _title(line.get("text", ""))),
                "merge or close PR #{0}: the board loop is done with it and leaves the merge to you".format(
                    line["last_pr"]),
                _days(now, line.get("last_step_at"))))
    if not switch_set(switches, "board_loop_paused"):
        for line in maintenance.get("current") or []:
            if line_stuck(line, now):
                owner.append(("backlog line `{0}` on #{1}: {2}".format(
                    line["id"], maintenance.get("number"), _title(line.get("text", ""))),
                    "find out why the board loop has not moved this line since its last step (`{0}`), "
                    "{1} UTC".format(line.get("last_step"), line["last_step_at"][:16].replace("T", " ")),
                    _days(now, line["last_step_at"])))
    _scripts_on_path()
    from board_backlog_edit import BODY_LIMIT_BYTES
    if (maintenance.get("bytes") or 0) > BACKLOG_BYTES_WARN_SHARE * BODY_LIMIT_BYTES:
        owner.append(("Maintenance backlog #{0}".format(maintenance.get("number")),
                      "move finished lines to an archive issue: the body is {0} KB, and GitHub drops every "
                      "edit past {1} KB without an error".format(
                          maintenance["bytes"] // 1024, BODY_LIMIT_BYTES // 1024), "-"))
    for name, workflow, last, said in stopped_reports(snap, now):
        owner.append(("the {0} report".format(name),
                      "find out why `{0}` stopped: {1}, so nothing it watches is being watched".format(
                          workflow, said),
                      _days(now, last + "T00:00:00Z") if last else "-"))
    return {"owner": owner, "pipeline": pipeline, "signals": signals}


def render(snap):
    rows = classify(snap)
    now_at = datetime.datetime.strptime(snap["now"], "%Y-%m-%dT%H:%M:%SZ")
    now = now_at.strftime("%Y-%m-%d %H:%M UTC")
    switches = snap.get("switches") or {}
    lines = [MARKER, ""]
    roadmap = snap.get("roadmap_number")
    lines.append("Updated {0} by the daily `board-status` job, which rewrites this "
                 "issue in place; edits here are lost.{1}".format(
                     now, " The plan is the Roadmap issue, #{0}.".format(roadmap) if roadmap else ""))
    lines.append("")

    ci = snap.get("main_ci")
    if not ci:
        ci_text = "unknown (no `lint · workflows` run on main found)"
    elif ci.get("status") != "completed":
        ci_text = "running on {0}".format(ci.get("sha", "")[:7])
        prev = ci.get("last_completed")
        if prev and prev.get("conclusion") == "success":
            ci_text += "; last completed run green on {0}".format(prev.get("sha", "")[:7])
        elif prev:
            ci_text += "; last completed run **{0}** on {1} ([run]({2}))".format(
                prev.get("conclusion") or "unknown", prev.get("sha", "")[:7], prev.get("url", ""))
    elif ci.get("conclusion") == "success":
        ci_text = "green on {0}".format(ci.get("sha", "")[:7])
    else:
        ci_text = "**red** on {0} ([run]({1}))".format(ci.get("sha", "")[:7], ci.get("url", ""))
    release = snap.get("release")
    if release:
        rel_text = "{0}, {1} ago".format(release["tag"], _days(
            datetime.datetime.strptime(snap["now"], "%Y-%m-%dT%H:%M:%SZ"),
            release.get("published_at")))
    else:
        rel_text = "none"

    def state(key, on_text, off_text):
        return on_text if switch_set(switches, key) else off_text

    lines.append("- **main:** {0}".format(ci_text))
    lines.append("- **last release:** {0}; auto-release {1}".format(
        rel_text, state("auto_release_paused", "**paused**", "on")))
    # The switches as the owner set them, so the line says what the pipeline
    # may do on its own: the board loop's kill switch, its merge switch for
    # its own fix PRs (constitution X), whether it may push a
    # workflow-file fix at all (docs/setup.md), and the lifecycle merge
    # switch. A paused loop merges nothing whatever its merge switch says.
    lines.append("- **board loop:** {0}; board auto-merge {1}; workflow-file fixes {2}; "
                 "lifecycle auto-merge {3}; backlog lines {4}".format(
                     state("board_loop_paused", "**paused**", "running"),
                     state("board_auto_merge", "on", "off"),
                     state("board_can_push_workflows", "allowed", "held for a maintainer"),
                     state("lifecycle_auto_merge", "on", "off"),
                     state("board_backlog_lines", "on", "off")))
    lines.append("")

    def table(title, header, items):
        lines.append("### {0} ({1})".format(title, len(items)))
        lines.append("")
        if not items:
            lines.append("Nothing.")
        else:
            lines.append("| Item | {0} | Open |".format(header))
            lines.append("|---|---|---|")
            for ref, what, age in items:
                lines.append("| {0} | {1} | {2} |".format(ref, what, age))
        lines.append("")

    table("Waiting on you", "What it needs", rows["owner"])
    table("In the pipeline", "Where it is", rows["pipeline"])

    maint = snap.get("maintenance")
    lines.append("### Maintenance backlog")
    lines.append("")
    if maint:
        lines.append("{0} open, {1} done on #{2}.".format(maint["open"], maint["done"], maint["number"]))
        # specs/121-board-backlog-line-items FR-018: the line the board loop
        # holds, named by the backlog issue and its line id.
        for line in maint.get("current") or []:
            lines.append("")
            lines.append("The board loop {4} line `{0}` on #{1}{2}: {3}".format(
                line["id"], maint["number"],
                " ({0})".format(line["detail"]) if line.get("detail") else "", line["text"],
                "waits for a person's merge on" if line_awaits_merge(line, snap.get("prs") or []) else
                "has not moved since {0} UTC on".format(line["last_step_at"][:16].replace("T", " "))
                if line_stuck(line, now_at) else "is working"))
        # specs/139 FR-003: a claim no loop marker names is a session's; the
        # loop never moves it, so a person releases it (board_backlog_edit.py
        # --op release --line-id ID) when its session is done with it.
        for line in maint.get("outside") or []:
            lines.append("")
            lines.append("Line `{0}` on #{1} is claimed outside the board loop, which leaves it "
                         "alone until a person releases it: {2}".format(
                             line["id"], maint["number"], line["text"]))
    else:
        lines.append("No open Maintenance backlog issue.")
    lines.append("")

    signals = rows["signals"]
    total = sum(len(v) for v in signals.values())
    lines.append("### Other open issues ({0})".format(total))
    lines.append("")
    if signals:
        for family in sorted(signals):
            nums = ", ".join("#{0}".format(n) for n in signals[family])
            lines.append("- `{0}`: {1}".format(family, nums))
    else:
        lines.append("None.")
    lines.append("")
    prs = snap.get("prs") or []
    loose = sorted(p["number"] for p in prs if not _spec_label(_labels(p)))
    lines.append("**Open pull requests:** {0}{1}".format(
        len(prs), "; not part of a lifecycle: {0}".format(
            ", ".join("#{0}".format(n) for n in loose)) if loose else ""))
    body = "\n".join(lines) + "\n"
    if snap.get("proof_list"):
        body = append_section(body, proof_list_block(snap["proof_list"], body))
    if snap.get("merge_evidence"):
        body = append_section(body, merge_evidence_block(snap["merge_evidence"], body))
    if snap.get("feature_health"):
        body = append_section(body, feature_health_block(snap["feature_health"], body))
    if snap.get("diagnosis"):
        body = append_section(body, _fitting_or_left_out(body, diagnosis_block(snap["diagnosis"]), "diagnosis"))
    if snap.get("unbuilt_specs"):
        body = append_section(body, unbuilt_specs_block(snap["unbuilt_specs"]))
    return body


def unbuilt_specs_block(rows):
    """Spec 137 FR-016: approved specs that live only on a `spec/*` branch,
    with no merged final PR. Each row: branch, spec, approved_at, status
    (`active` or `abandoned`), issue."""
    out = ["### Approved, unbuilt specs ({0})".format(len(rows)), ""]
    out.append("| Branch | Spec | Approved | Status | Issue |")
    out.append("|---|---|---|---|---|")
    for r in rows:
        out.append("| `{0}` | {1} | {2} | {3} | {4} |".format(
            r["branch"], r["spec"], r.get("approved_at") or "unknown", r["status"],
            "#{0}".format(r["issue"]) if r.get("issue") else "none"))
    return "\n".join(out) + "\n"


def unbuilt_specs_snapshot(repo, gh_json=None):
    """Rows for `unbuilt_specs_block`, or None when the branches cannot be
    read (the section is then left out, never guessed)."""
    gh_json = gh_json or _gh_json
    try:
        # matching-refs lists only refs under spec/, paged until a short page,
        # so a repository with many other branches never hides a spec branch.
        branches = []
        for page in range(1, 51):
            batch = gh_json("repos/{0}/git/matching-refs/heads/spec/?per_page=100&page={1}".format(
                repo, page)) or []
            branches += [{"name": r.get("ref", "")[len("refs/heads/"):]} for r in batch]
            if len(batch) < 100:
                break
        rows = []
        for b in branches:
            name = b.get("name", "")
            if not name.startswith("spec/"):
                continue
            slug = name[len("spec/"):]
            spec = "specs/" + slug
            meta_obj = gh_json("repos/{0}/contents/{1}/spec-meta.json?ref={2}".format(
                repo, spec, name), absent_on_404=True)
            if not meta_obj:
                continue
            meta = json.loads(base64.b64decode(meta_obj["content"]))
            ap = meta.get("approval")
            if not isinstance(ap, dict):
                continue
            merged = gh_json("repos/{0}/pulls?head={1}:{2}&state=all&per_page=20".format(
                repo, repo.split("/")[0], name)) or []
            if any(p.get("merged_at") for p in merged):
                continue
            # FR-018: abandoned means the lifecycle issue is closed while the
            # final PR has not merged (checked above), read from the issue
            # itself, so a reopened lifecycle reads active again; never the
            # branch's own stage or abandoned flag.
            issue = meta.get("issue")
            status = "active"
            if isinstance(issue, int) and not isinstance(issue, bool):
                state = (gh_json("repos/{0}/issues/{1}".format(repo, issue)) or {}).get("state")
                if state not in ("open", "closed"):
                    raise ValueError("issue #{0} state unreadable".format(issue))
                status = "abandoned" if state == "closed" else "active"
            rows.append({"branch": name, "spec": spec, "approved_at": ap.get("merged_at"),
                         "status": status, "issue": issue})
        return rows
    except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
        return None


def append_section(body, block):
    """`body` with section `block` after it: the one place render joins a
    section on, so the fit checks measure exactly this string. An empty block
    (a section left out for size) adds nothing, not even the separator."""
    return body + "\n" + block if block else body


def _scripts_on_path():
    """Put this directory on sys.path once, however often a reader that
    imports a sibling module runs (#889)."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)


def section_fits(body, block):
    """True when append_section(body, block) stays within MAX_BODY_UNITS."""
    _scripts_on_path()
    import board_spec_request_body as bsrb
    return bsrb.utf16_len(append_section(body, block)) <= bsrb.MAX_BODY_UNITS


def _fitting_or_left_out(body, block, what):
    """`block` when it fits after `body`, else "" with a log line: leaving the
    section out beats pushing the whole body past the limit and failing the
    publish."""
    if section_fits(body, block):
        return block
    print("board-status: the {0} section was left out; the body has no room even for its notice".format(what),
          file=sys.stderr)
    return ""


# --------------------------------------------------------------------------
# The proof list's section (specs/124-merge-proof-list, contracts/
# proof-list-report.md). wing-commander-proof-list.yml builds the content;
# this file is the only writer. The constants below are the one home of the
# names verify-board-status.py checks against the workflow file.
# --------------------------------------------------------------------------
PROOF_LIST_WORKFLOW = "wing-commander-proof-list.yml"
PROOF_LIST_ARTIFACT = "proof-list-section"
# The file inside that artifact: wc_proof_list.SECTION_FILE is this constant,
# and verify-proof-list.py checks the workflow's `--out` and `path:` (#889).
PROOF_LIST_FILE = "proof-list-section.json"
PROOF_LIST_BUILD_STEP = "Build the proof list"
PROOF_LIST_STALE_HOURS = 48
PROOF_LIST_NOTICES = {
    "paused": "The proof list is paused (`WING_COMMANDER_PROOF_LIST_PAUSED`).",
    "failed": "The proof list's latest build did not succeed, or is more than 48 hours old.",
    "never": "The proof list has never been built.",
    "unreadable": "The proof list's build history or artifact could not be read this time.",
}


# The feature-health section (specs/126-feature-health, contracts/
# feature-health-report.md). wing-commander-feature-health.yml builds the
# content; this file is the only writer.
FEATURE_HEALTH_WORKFLOW = "wing-commander-feature-health.yml"
FEATURE_HEALTH_ARTIFACT = "feature-health-section"
FEATURE_HEALTH_BUILD_STEP = "Build the feature health section"
FEATURE_HEALTH_STALE_HOURS = 48
FEATURE_HEALTH_MARKER = "<!-- wing-commander-feature-health -->"
FEATURE_HEALTH_MARKER_END = "<!-- /wing-commander-feature-health -->"
FEATURE_HEALTH_NOTICES = {
    "paused": "Feature health is paused (`WING_COMMANDER_FEATURE_HEALTH_PAUSED`).",
    "failed": "Feature health's latest build failed.",
    "never": "Feature health is not yet built.",
    "unreadable": "Feature health: could not read the latest build.",
}


def feature_health_block(fhs, body):
    """The section for snapshot entry `fhs`, placed after `body`. The table is
    dropped (call-outs kept) when the whole section would not fit."""
    status = fhs.get("status", "unreadable")
    last_good = (fhs.get("last_good_at") or "never")[:10]
    if status in ("built", "stale"):
        text = fhs["section"].rstrip("\n")
        stale = ""
        if status == "stale":
            stale = "\n\n_Stale: this build is from {0}, more than {1} hours old._".format(
                (fhs.get("built_at") or "an unknown date")[:10], FEATURE_HEALTH_STALE_HOURS)
        for candidate in (text, shorten_feature_health(text)):
            # The stale line goes inside the end marker so a consumer replacing
            # the marker-delimited block takes it along.
            block = _with_stale(candidate, stale) + "\n"
            if section_fits(body, block):
                return block
        block = "{0}\nFeature health's section was too large for this issue's body. The last good build was {1}.\n{2}\n".format(
            FEATURE_HEALTH_MARKER, last_good, FEATURE_HEALTH_MARKER_END)
        return _fitting_or_left_out(body, block, "feature-health")
    notice = FEATURE_HEALTH_NOTICES.get(status, FEATURE_HEALTH_NOTICES["unreadable"])
    if status != "never":
        notice += " The last good build was {0}.".format(last_good)
    return _fitting_or_left_out(
        body, "{0}\n{1}\n{2}\n".format(FEATURE_HEALTH_MARKER, notice, FEATURE_HEALTH_MARKER_END), "feature-health")


def _with_stale(text, stale):
    """`text` (a marker-delimited section) with `stale` placed before its end marker."""
    text = text.rstrip("\n")
    if not stale:
        return text
    if text.endswith(FEATURE_HEALTH_MARKER_END):
        return text[:-len(FEATURE_HEALTH_MARKER_END)].rstrip("\n") + stale + "\n" + FEATURE_HEALTH_MARKER_END
    return text + stale


def shorten_feature_health(text):
    """Drop the table, keep the call-outs (over-size body, research D8). The one
    home; wc_feature_health.shorten_section is this function. Text with no
    table is returned as it is, end marker included."""
    if "<details>" not in text:
        return text.rstrip("\n")
    head, _sep, tail = text.partition("<details>")
    end = tail.partition("</details>")[2]
    short = (head.rstrip("\n") + "\n\n_Table shortened: it did not fit this issue's body._\n"
             + end.lstrip("\n")).rstrip("\n")
    # An unterminated <details> takes the rest of the text with it, end marker
    # included; put the marker back so the next build reads a closed section.
    if FEATURE_HEALTH_MARKER_END in text and not short.endswith(FEATURE_HEALTH_MARKER_END):
        short += "\n" + FEATURE_HEALTH_MARKER_END
    return short


def _pl_block(status, built, last_good, summary, content, tag="wc-proof-list"):
    return ('<!-- {5}:begin status="{0}" built="{1}" last-good="{2}" -->\n'
            "<details><summary>{3}</summary>\n\n{4}\n</details>\n"
            "<!-- {5}:end -->\n").format(status, built, last_good, summary, content.rstrip("\n"), tag)


def _section_block(pl, body, label, notices, tag, keys=("full", "names_only")):
    """The section for snapshot entry `pl`, placed after `body`: the full form
    if the whole body fits MAX_BODY_UNITS, else names-only, else the failed
    notice, else nothing (logged; as feature_health_block). Entries are never
    dropped for size (FR-020). The one renderer of
    every built-by-another-workflow section (proof list, merge evidence)."""
    status = pl.get("status", "unreadable")
    last_good = pl.get("last_good_at") or "never"
    notice = None
    if status == "built":
        section = pl.get("section") or {}
        built = section.get("built_at", "none")
        summary = "{0}: built {1} (window 30 days)".format(label, built[:10])
        for key in keys:
            block = _pl_block("built", built, last_good, summary, section.get(key, ""), tag)
            if section_fits(body, block):
                return block
        status, notice = "failed", "The {0} was too large for this issue's body.".format(label.lower())
    notice = notice or notices.get(status, notices["unreadable"])
    when = {"never": "there has never been a good build"}.get(
        last_good, "the last good build was {0}".format(last_good))
    if last_good == "unknown":
        when = "the last good build's date is unknown"
    return _fitting_or_left_out(
        body, _pl_block(status, "none", last_good, "{0}: {1}".format(label, status),
                        "{0} {1}.".format(notice, when[0].upper() + when[1:]), tag), label.lower())


CANDIDATE_CONFIRM_HOURS = 24
# Rows shown, so the appended list cannot push the section past its limit.
CANDIDATE_LIST_CAP = 10


def unconfirmed_candidates(section):
    """specs/141 FR-012: the merge re-drive candidates, oldest first, that the
    section's build (the section's own `built_at`, so the same build always
    gives the same list) found older than a day with nothing on record.
    Every candidate in the section is in state 4 or 5, which means nothing is
    on record. Each is {"pr", "run", "age_days"}."""
    import datetime

    def parse(value):
        return datetime.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")

    try:
        built = parse(section.get("built_at") or "")
    except ValueError:
        return []
    rows = []
    for item in section.get("candidates") or ():
        try:
            age = built - parse(item.get("posted_at") or "")
        except ValueError:
            continue
        if age >= datetime.timedelta(hours=CANDIDATE_CONFIRM_HOURS):
            rows.append((parse(item["posted_at"]), item.get("pr"), item.get("run"), age.days))
    return [{"pr": pr, "run": run, "age_days": days} for _when, pr, run, days in sorted(rows, key=lambda r: r[0])]


def candidate_list_text(section):
    """The "Candidate runs nobody has confirmed" list, or "" when none."""
    rows = unconfirmed_candidates(section)
    if not rows:
        return ""
    lines = ["", "Candidate runs nobody has confirmed (oldest first):", ""]
    for row in rows[:CANDIDATE_LIST_CAP]:
        pr = "PR #{0}".format(row["pr"]) if row["pr"] is not None else "direct push"
        lines.append("- {0}, run {1}, {2} day(s) old".format(pr, row["run"] or "unknown", row["age_days"]))
    if len(rows) > CANDIDATE_LIST_CAP:
        lines.append("- and {0} more".format(len(rows) - CANDIDATE_LIST_CAP))
    return "\n".join(lines) + "\n"


def proof_list_block(pl, body):
    section = pl.get("section") if pl.get("status") == "built" else None
    extra = candidate_list_text(section) if section else ""
    keys = ("full", "names_only")
    if extra:
        # The list is tried last-resort-first: each form with the list, then
        # without it, so a section too large with the list still shows.
        section = dict(section,
                       full_list=(section.get("full") or "").rstrip("\n") + "\n" + extra,
                       names_only_list=(section.get("names_only") or "").rstrip("\n") + "\n" + extra)
        pl = dict(pl, section=section)
        keys = ("full_list", "full", "names_only_list", "names_only")
    return _section_block(pl, body, "Proof list", PROOF_LIST_NOTICES, "wc-proof-list", keys)


# --------------------------------------------------------------------------
# The merge evidence audit's section (specs/125-merge-evidence-audit,
# contracts/merge-evidence-report.md). wing-commander-merge-evidence.yml
# builds the content; this file only displays it. The artifact name is
# wc_merge_evidence.SECTION_ARTIFACT (its one home); verify-merge-evidence.py
# and verify-board-status.py check these constants against the workflow.
# --------------------------------------------------------------------------
MERGE_EVIDENCE_WORKFLOW = "wing-commander-merge-evidence.yml"
MERGE_EVIDENCE_ARTIFACT = "merge-evidence-section"
MERGE_EVIDENCE_FILE = "merge-evidence-section.json"
MERGE_EVIDENCE_BUILD_STEP = "Build the audit"
# The workflow's `run-name:` for the runs that carry the daily audit job;
# the hourly verdict runs have another title and are not the audit.
MERGE_EVIDENCE_AUDIT_TITLES = ("merge-evidence audit", "merge-evidence dispatch both",
                               "merge-evidence dispatch audit")
MERGE_EVIDENCE_NOTICES = {
    "paused": "The merge evidence audit is paused (`WING_COMMANDER_MERGE_EVIDENCE_PAUSED`).",
    "failed": "The merge evidence audit's latest build did not succeed, or is more than 48 hours old.",
    "never": "The merge evidence audit has never been built.",
    "unreadable": "The merge evidence audit's build history or artifact could not be read this time.",
}


def merge_evidence_block(me, body):
    return _section_block(me, body, "Merge evidence audit", MERGE_EVIDENCE_NOTICES, "wc-merge-evidence")


# --------------------------------------------------------------------------
# Runtime half: read the board, write the issue. Never run by the fixtures.
# --------------------------------------------------------------------------
def _gh(args):
    r = subprocess.run(["gh"] + args, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        sys.stderr.write("board-status: gh {0} failed: {1}\n".format(args[1] if len(args) > 1 else "", r.stderr.strip()))
        raise subprocess.CalledProcessError(r.returncode, ["gh"] + args, r.stdout, r.stderr)
    return r.stdout


def _gh_lines(path, jq):
    _scripts_on_path()
    import wc_json_lines
    # `gh --jq` prints a string result raw rather than JSON-encoded, so
    # every program is wrapped in `tojson`: one JSON value per line.
    out = _gh(["api", "--paginate", path, "--jq", "{0} | tojson".format(jq)])
    return wc_json_lines.parse(out)


def _gh_json(path, absent_on_404=False):
    """One object from `gh api`. A failed read raises, so a transient error
    never reads as main having no CI run or the repository no release
    (#889); only a 404 where absent_on_404 says so (a repository with no
    release yet) is None."""
    r = subprocess.run(["gh", "api", path], capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0 and absent_on_404 and "HTTP 404" in r.stderr:
        return None
    if r.returncode != 0:
        sys.stderr.write("board-status: gh api {0} failed: {1}\n".format(path, r.stderr.strip()))
        raise subprocess.CalledProcessError(r.returncode, ["gh", "api", path], r.stdout, r.stderr)
    return json.loads(r.stdout) if r.stdout.strip() else None


def current_lines(body, comments=None, bot_login=""):
    """The backlog lines the board loop has claimed (annotation state
    `in-progress`), parsed by board_backlog_lines -- the single home of the
    line grammar (specs/121-board-backlog-line-items FR-018). With the
    backlog issue's `comments`, a line no qualifying loop marker names is a
    session's claim and is left out (outside_lines() lists it; specs/139
    FR-003); without them, or without the loop's `bot_login`, every
    in-progress line counts. With both, each row carries the newest marker's
    `last_step` and `last_step_at`, which line_stuck() reads."""
    _scripts_on_path()
    import board_backlog_lines as bbl
    skip, newest = set(), {}
    if comments is not None:
        skip = {line["id"] for line in bbl.claimed_outside_lines(body, comments, bot_login)}
        if bot_login:
            newest = bbl.newest_line_steps(comments, bot_login)
    return [dict({"id": line["id"], "text": line["text"], "detail": line["detail"] or ""},
                 **newest.get(line["id"], {}))
            for line in bbl.parse_lines(body)
            if not line["checked"] and line["state"] == "in-progress" and line["id"] not in skip]


def outside_lines(body, comments, bot_login=""):
    """The in-progress lines claimed outside the loop (specs/139 FR-003):
    no qualifying marker of the loop's `bot_login` (board-status.yml's
    BOT_LOGIN) names them, so the loop leaves them alone until a person
    releases them with board_backlog_edit.py --op release. No login, no
    list: the loop's account is never guessed from the comments."""
    _scripts_on_path()
    import board_backlog_lines as bbl
    return [{"id": line["id"], "text": line["text"], "detail": line["detail"] or ""}
            for line in bbl.claimed_outside_lines(body, comments, bot_login)]


def asked_lines(body, repo, issue_number, comments=None):
    """The backlog lines annotated `asked` (specs/149): id, text and the
    link to the question comment their token names."""
    _scripts_on_path()
    import board_backlog_lines as bbl
    created = {str(c.get("id")): c.get("created_at") for c in comments or [] if c.get("id")}
    return [{"id": line["id"], "text": line["text"],
             "asked_at": created.get((line["detail"] or "").strip()),
             "question_url": "https://github.com/{0}/issues/{1}#issuecomment-{2}".format(
                 repo, issue_number, (line["detail"] or "").strip())}
            for line in bbl.parse_lines(body)
            if not line["checked"] and line["state"] == "asked"]


def snapshot(repo, switches, bot_login=None):
    if bot_login is None:
        bot_login = os.environ.get("BOT_LOGIN") or switches.get("bot_login") or ""
    item_jq = ('.[] | {number, title, created_at, pull_request: (.pull_request != null), '
               'labels: [.labels[].name], body: (.body // ""), user_type: .user.type, user_login: .user.login}')
    items = _gh_lines("repos/{0}/issues?state=open&per_page=100".format(repo), item_jq)
    issues = [i for i in items if not i["pull_request"]]
    prs = [i for i in items if i["pull_request"]]
    maintenance = None
    roadmap = None
    for issue in issues:
        if TRACKING_LABEL not in issue["labels"]:
            continue
        if issue["title"].startswith("Maintenance backlog") and maintenance is None:
            body = issue["body"].splitlines()
            # specs/139 FR-003: the loop's markers tell its lines from a
            # session's. Comments that cannot be read leave every claimed
            # line in `current` and none listed outside, never a guess.
            try:
                comments = _gh_lines(
                    "repos/{0}/issues/{1}/comments?per_page=100".format(repo, issue["number"]),
                    '.[] | {id, created_at, body: (.body // ""), user: {login: .user.login, type: .user.type}}')
                outside = outside_lines(issue["body"], comments, bot_login)
            except (subprocess.CalledProcessError, ValueError):
                comments, outside = None, []
            maintenance = {"number": issue["number"],
                           "open": sum(1 for l in body if l.lstrip().startswith("- [ ]")),
                           "done": sum(1 for l in body if l.lstrip().lower().startswith("- [x]")),
                           "bytes": len(issue["body"].encode("utf-8")),
                           "current": current_lines(issue["body"], comments, bot_login),
                           "outside": outside,
                           "asked": asked_lines(issue["body"], repo, issue["number"], comments)}
        elif issue["title"].startswith("Roadmap") and roadmap is None:
            roadmap = issue["number"]
    for issue in issues:
        if TRACKING_LABEL not in issue["labels"] and "spec-request" not in issue["labels"] and bot_login:
            # The loop's newest marker on the issue: handed off to a person
            # means its fix PR waits for a merge (classify()). Unreadable
            # comments leave the issue as it was.
            try:
                found = _board_marker_of(_gh_lines(
                    "repos/{0}/issues/{1}/comments?per_page=100".format(repo, issue["number"]),
                    '.[] | {created_at, body: (.body // ""), user: {login: .user.login, type: .user.type}}'),
                    bot_login)
            except (subprocess.CalledProcessError, ValueError):
                found = None
            if found and found.get("step") in _handoff_steps():
                try:
                    issue["awaiting_merge_pr"] = int(found.get("pr"))
                except (TypeError, ValueError):
                    pass
        if "stage:clarify" in issue["labels"]:
            # Who spoke last between the bot (its questions) and a
            # maintainer (the answers; spec 134: clarify acts on a maintainer's
            # reply only). Anyone else's comment answers nothing.
            speakers = _gh_lines("repos/{0}/issues/{1}/comments?per_page=100".format(
                repo, issue["number"]),
                '.[] | select(.user.type == "Bot" or '
                '(.author_association | IN("OWNER", "MEMBER", "COLLABORATOR"))) | .user.type')
            issue["last_comment_by_bot"] = bool(speakers) and speakers[-1] == "Bot"
        issue.pop("body", None)
    # branch=main also matches a fork PR whose head branch is its own main,
    # so the first run on this repository's main that is not a PR run.
    runs = _gh_json("repos/{0}/actions/workflows/{1}/runs?branch=main&per_page=20".format(
        repo, LINT_WORKFLOW)) or {}
    own = [r for r in runs.get("workflow_runs") or []
           if r.get("event") != "pull_request"
           and (r.get("head_repository") or {}).get("full_name") == repo]

    def ci_of(r):
        return {"status": r.get("status"), "conclusion": r.get("conclusion"),
                "sha": r.get("head_sha", ""), "url": r.get("html_url", "")}

    main_ci = ci_of(own[0]) if own else None
    if main_ci and main_ci["status"] != "completed":
        # The newest run is still going: keep the newest finished run's
        # verdict beside it, so a red one is not hidden.
        done = next((r for r in own if r.get("status") == "completed"), None)
        main_ci["last_completed"] = ci_of(done) if done else None
    rel = _gh_json("repos/{0}/releases/latest".format(repo), absent_on_404=True)
    release = {"tag": rel["tag_name"], "published_at": rel.get("published_at")} if rel else None
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"now": now, "issues": issues, "prs": prs, "maintenance": maintenance, "bot_login": bot_login,
            "roadmap_number": roadmap, "release": release, "main_ci": main_ci,
            "switches": switches, "proof_list": proof_list_snapshot(repo, switches),
            "merge_evidence": merge_evidence_snapshot(repo, switches),
            "feature_health": feature_health_snapshot(repo, switches),
            "diagnosis": diagnosis_snapshot(repo),
            "unbuilt_specs": unbuilt_specs_snapshot(repo)}


def _gh_obj(path):
    return json.loads(_gh(["api", path]))


def _build_step_ok(repo, run_id, step_name=None):
    step_name = step_name or PROOF_LIST_BUILD_STEP
    jobs = _gh_obj("repos/{0}/actions/runs/{1}/jobs?per_page=100".format(repo, run_id)).get("jobs") or []
    return any(step.get("name") == step_name and step.get("conclusion") == "success"
               for job in jobs for step in job.get("steps") or [])


def proof_list_snapshot(repo, switches, now=None, gh_obj=None, build_ok=None, download=None):
    """The proof list's section status; see section_snapshot()."""
    return section_snapshot(repo, switches, PROOF_LIST_WORKFLOW, PROOF_LIST_ARTIFACT, "proof_list_paused",
                            now, gh_obj, build_ok or (lambda rid: _build_step_ok(repo, rid)), download)


def merge_evidence_snapshot(repo, switches, now=None, gh_obj=None, build_ok=None, download=None):
    """The merge evidence audit's section status; only the daily audit's runs
    count (the hourly verdict runs never build the section)."""
    return section_snapshot(repo, switches, MERGE_EVIDENCE_WORKFLOW, MERGE_EVIDENCE_ARTIFACT,
                            "merge_evidence_paused", now, gh_obj,
                            build_ok or (lambda rid: _build_step_ok(repo, rid, MERGE_EVIDENCE_BUILD_STEP)),
                            download, titles=MERGE_EVIDENCE_AUDIT_TITLES, filename=MERGE_EVIDENCE_FILE)


# The events a read-only watcher's own runs come from. A pull_request run
# executes the PR's copy of the workflow (a fork's, with a head branch it
# can name `main`), so its artifacts are never this repository's output.
TRUSTED_RUN_EVENTS = ("schedule", "workflow_dispatch")
# section_snapshot pages 100 completed runs at a time looking for the latest
# good build, and stops at the end of the history, once a page's runs are all
# older than SECTION_LOOKBACK_DAYS, or at SECTION_RUN_PAGES pages (the merge
# evidence workflow has ~25 runs a day). Stopping early is said as "not found
# within ...", never as "never" (#1173 round 5, finding 8).
SECTION_RUN_PAGES = 10
SECTION_LOOKBACK_DAYS = 31


def trusted_watcher_run(run, repo):
    """The one home of "this run is the repository's own scheduled or
    dispatched run" (the section readers here and
    wc_merge_evidence.download_ledger): its event is a schedule or a
    dispatch and its head repository is `repo`, never a fork."""
    return ((run or {}).get("event") in TRUSTED_RUN_EVENTS
            and ((run or {}).get("head_repository") or {}).get("full_name") == repo)


def section_snapshot(repo, switches, workflow, artifact, switch_key, now, gh_obj, build_ok, download,
                     titles=None, filename=PROOF_LIST_FILE, stale_hours=PROOF_LIST_STALE_HOURS,
                     load=None, stale_keeps_section=False):
    """The section's status (research D17): paused, never, failed, built or
    unreadable, plus the last good build's time. The readers are parameters so
    verify-board-status.py drives every branch. `load` (default: the JSON
    section's reader) and `stale_keeps_section` serve feature health."""
    gh_obj = gh_obj or _gh_obj
    now = now or datetime.datetime.now(datetime.timezone.utc)
    paused = switch_set(switches, switch_key)
    last_good = "unknown"
    try:
        default = gh_obj("repos/{0}".format(repo))["default_branch"]
        # Pages of 100 until the latest good build is found (a page-count
        # bound, not a run count of one day: #1173 review R3).
        runs, found, good_ok, cut_short = [], "never", {}, None
        oldest_kept = (now.replace(tzinfo=None) - datetime.timedelta(days=SECTION_LOOKBACK_DAYS)).strftime(
            "%Y-%m-%dT%H:%M:%S")
        for page in range(1, SECTION_RUN_PAGES + 1):
            try:
                batch = gh_obj("repos/{0}/actions/workflows/{1}/runs?status=completed&branch={2}"
                               "&per_page=100&page={3}".format(repo, workflow, default, page)).get("workflow_runs") or []
            except subprocess.CalledProcessError as exc:
                if "HTTP 404" not in (exc.stderr or ""):
                    raise
                batch = []
            for run in batch:
                if not trusted_watcher_run(run, repo) or (titles is not None and run.get("display_title") not in titles):
                    continue
                runs.append(run)
                if found == "never":
                    good_ok[run["id"]] = build_ok(run["id"]) if run.get("conclusion") == "success" else False
                    if good_ok[run["id"]]:
                        found = run.get("run_started_at") or run.get("created_at") or "unknown"
            if found != "never" or len(batch) < 100:
                break
            if max((r.get("run_started_at") or r.get("created_at") or "")[:19] for r in batch) < oldest_kept:
                cut_short = "not found in the last {0} days".format(SECTION_LOOKBACK_DAYS)
                break
            if page == SECTION_RUN_PAGES:
                cut_short = "not found within the newest {0} runs".format(SECTION_RUN_PAGES * 100)
        if found == "never" and cut_short:
            found = cut_short
        # Set only once the history was read: a failed read leaves "unknown".
        last_good = found
        if paused:
            return {"status": "paused", "last_good_at": last_good}
        if not runs:
            # No audit within the bound is not "never built": older runs exist.
            return {"status": "failed", "last_good_at": cut_short} if cut_short else \
                {"status": "never", "last_good_at": "never"}
        latest = runs[0]
        if latest.get("conclusion") != "success":
            return {"status": "failed", "last_good_at": last_good}
        started = datetime.datetime.strptime((latest.get("run_started_at") or "")[:19], "%Y-%m-%dT%H:%M:%S")
        stale = (now.replace(tzinfo=None) - started) > datetime.timedelta(hours=stale_hours)
        if stale and not stale_keeps_section:
            return {"status": "failed", "last_good_at": last_good}
        if not good_ok.get(latest["id"]):
            return {"status": "paused", "last_good_at": last_good}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                if download:
                    download(repo, latest["id"], tmp)
                else:
                    _download_section(repo, latest["id"], tmp, artifact)
                if load:
                    section = load(tmp)
                else:
                    with open(os.path.join(tmp, filename), encoding="utf-8") as fh:
                        section = json.load(fh)
                    # A non-string here would make render() raise and stop the
                    # whole Board status rewrite, so it is unreadable instead.
                    if section.get("schema") != 1 or not all(
                            isinstance(section.get(key), str) and section.get(key)
                            for key in ("full", "names_only", "built_at")):
                        raise ValueError("malformed section")
        except (OSError, ValueError, TypeError, AttributeError, subprocess.CalledProcessError):
            return {"status": "unreadable", "last_good_at": last_good}
        snap = {"status": "stale" if stale else "built", "last_good_at": last_good, "section": section}
        if stale_keeps_section:
            snap["built_at"] = latest.get("run_started_at")
        return snap
    except (subprocess.CalledProcessError, ValueError, KeyError, OSError, TypeError, AttributeError):
        return {"status": "paused" if paused else "unreadable", "last_good_at": last_good}


def _download_section(repo, run_id, directory, artifact=PROOF_LIST_ARTIFACT):
    _gh(["run", "download", str(run_id), "-R", repo, "-n", artifact, "-D", directory])


def feature_health_snapshot(repo, switches, now=None, gh_obj=None, build_ok=None, download=None):
    """The feature-health section's status: built, paused, failed, never,
    unreadable, or stale (older than 48h; the content is kept), plus the last
    good build (contracts/feature-health-report.md "Writer statuses")."""
    def load(directory):
        with open(os.path.join(directory, FEATURE_HEALTH_ARTIFACT + ".md"), encoding="utf-8") as fh:
            text = fh.read()
        if FEATURE_HEALTH_MARKER not in text or "Feature health" not in text:
            raise ValueError("malformed section")
        return text
    return section_snapshot(repo, switches, FEATURE_HEALTH_WORKFLOW, FEATURE_HEALTH_ARTIFACT,
                            "feature_health_paused", now, gh_obj,
                            build_ok or (lambda rid: _build_step_ok(repo, rid, FEATURE_HEALTH_BUILD_STEP)),
                            download, stale_hours=FEATURE_HEALTH_STALE_HOURS, load=load,
                            stale_keeps_section=True)


# --------------------------------------------------------------------------
# The feature diagnosis block (specs/152-feature-health-diagnosis FR-009). The
# one "Waiting on you" row per stopped report is stopped_reports()'s (FR-012);
# nothing here adds a second.
# --------------------------------------------------------------------------
DIAGNOSIS_WORKFLOW = "wing-commander-feature-diagnosis.yml"
DIAGNOSIS_ARTIFACT = "diagnosis-status"
DIAGNOSIS_MARKER = "<!-- wing-commander-diagnosis -->"
DIAGNOSIS_MARKER_END = "<!-- /wing-commander-diagnosis -->"


def diagnosis_block(ds):
    """The diagnosis block from the status artifact (data-model.md): one line
    per open episode, plus the skipped, paused and cause-not-worked-out
    notices. Spec 126's section is not touched."""
    # The opener carries the time the diagnosis last built its status, the
    # signal only the diagnosis produces (registry "feature diagnosis", MF-019);
    # a green staleness run never moves it.
    built = (ds.get("data") or {}).get("built_at") if ds.get("status") != "unreadable" else None
    opener = DIAGNOSIS_MARKER if not built else '<!-- wing-commander-diagnosis status="built" built="{0}" -->'.format(built)
    out = [opener, "### Feature diagnosis", ""]
    if ds.get("status") == "unreadable":
        out.append("The feature diagnosis's latest status could not be read.")
    else:
        data = ds.get("data") or {}
        if data.get("paused"):
            out.append("The feature diagnosis is paused (`WING_COMMANDER_FEATURE_DIAGNOSIS_PAUSED`).")
        skip = data.get("skipped")
        if skip:
            out.append("The feature diagnosis was skipped: {0} (last good run: {1}).".format(
                skip.get("why"), skip.get("last_good_run") or "none"))
        if data.get("cause_not_worked_out"):
            out.append("Cause not worked out for: {0}.".format(", ".join(
                "`{0}`".format(n) for n in data["cause_not_worked_out"])))
        eps = data.get("episodes") or {}
        for name, ep in sorted(eps.items()):
            out.append("- `{0}` — {1} — {2}".format(
                name, ep.get("state"), "[record]({0})".format(ep["record_url"]) if ep.get("record_url")
                else "not yet diagnosed"))
        if not eps and len(out) == 3:
            out.append("No open episodes.")
    out.append(DIAGNOSIS_MARKER_END)
    return "\n".join(out) + "\n"


def diagnosis_snapshot(repo, gh_obj=None, download=None):
    """The newest diagnosis status artifact, or None when the workflow has
    never produced one; {"status": "unreadable"} when it cannot be read.
    Reads completed runs, not only successful ones: a run that ended red after
    uploading the status still carries the records that landed (MF-034)."""
    gh_obj = gh_obj or _gh_obj
    try:
        runs = gh_obj("repos/{0}/actions/workflows/{1}/runs?status=completed&per_page=10".format(
            repo, DIAGNOSIS_WORKFLOW)).get("workflow_runs") or []
        for run in runs:
            arts = gh_obj("repos/{0}/actions/runs/{1}/artifacts".format(repo, run["id"])).get("artifacts") or []
            if not any(a.get("name") == DIAGNOSIS_ARTIFACT and not a.get("expired") for a in arts):
                continue
            with tempfile.TemporaryDirectory() as tmp:
                (download or _download_section)(repo, run["id"], tmp, DIAGNOSIS_ARTIFACT)
                with open(os.path.join(tmp, "diagnosis-status.json"), encoding="utf-8") as fh:
                    return {"status": "built", "data": json.load(fh)}
        return None
    except (subprocess.CalledProcessError, ValueError, KeyError, OSError, TypeError, AttributeError):
        return {"status": "unreadable"}


def publish(repo, body):
    mine = _gh_lines("repos/{0}/issues?state=open&labels={1}&per_page=100".format(
        repo, TRACKING_LABEL),
        '.[] | select(.user.type == "Bot" and .title == "{0}") | select((.body // "") | contains("{1}")) | .number'.format(
            TITLE, MARKER))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        if mine:
            json.dump({"body": body}, fh)
            path = "repos/{0}/issues/{1}".format(repo, min(mine))
            method = "PATCH"
        else:
            json.dump({"title": TITLE, "body": body, "labels": [TRACKING_LABEL]}, fh)
            path = "repos/{0}/issues".format(repo)
            method = "POST"
        payload = fh.name
    _gh(["api", "-X", method, path, "--input", payload])
    return path


# Each switch and the env name board-status.yml passes it under; the
# repository variable is that name prefixed with WING_COMMANDER_. The one
# home of this mapping: the whats-on-me skill's board_now.py reads it too.
SWITCH_ENV = {
    "auto_release_paused": "AUTO_RELEASE_PAUSED",
    "board_auto_merge": "BOARD_AUTO_MERGE",
    "board_backlog_lines": "BOARD_BACKLOG_LINES",
    "board_can_push_workflows": "BOARD_CAN_PUSH_WORKFLOWS",
    "board_loop_paused": "BOARD_LOOP_PAUSED",
    "lifecycle_auto_merge": "LIFECYCLE_AUTO_MERGE",
    "feature_health_paused": "FEATURE_HEALTH_PAUSED",
    "merge_evidence_paused": "MERGE_EVIDENCE_PAUSED",
    "proof_list_paused": "PROOF_LIST_PAUSED",
    "review_gate_paused": "LIFECYCLE_REVIEW_GATE_PAUSED",
    "tasks_review": "TASKS_REVIEW",
}


# The board loop's login when WING_COMMANDER_BOT_LOGIN is unset: the default
# board-status.yml gives BOT_LOGIN (verify-board-status.py compares the two).
DEFAULT_BOT_LOGIN = "wing-commander-bot[bot]"


def switches_from(get):
    """The switches dict snapshot() takes, with get(env_name) -> raw value.
    It carries the loop's login too, so a reader that passes only this dict
    (board_now.py) still sees a stuck line (#889)."""
    switches = {key: get(env) or "" for key, env in SWITCH_ENV.items()}
    switches["tasks_review"] = switches["tasks_review"].strip().lower()
    switches["bot_login"] = get("BOT_LOGIN") or DEFAULT_BOT_LOGIN
    return switches


def main(argv):
    if len(argv) >= 3 and argv[1] == "render":
        with open(argv[2], encoding="utf-8") as fh:
            sys.stdout.write(render(json.load(fh)))
        return 0
    if len(argv) == 2 and argv[1] == "publish":
        repo = os.environ["GITHUB_REPOSITORY"]
        body = render(snapshot(repo, switches_from(lambda env: os.environ.get(env, ""))))
        target = publish(repo, body)
        print("board-status: wrote {0}".format(target))
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(body)
        return 0
    sys.stderr.write(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

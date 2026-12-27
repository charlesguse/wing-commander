#!/usr/bin/env python3
"""The lifecycle review gate's side of a `final` round
(specs/151-gate-shared-reviewer-memory, FR-007, FR-008, FR-009, FR-011,
FR-012).

The gate keeps no memory of its own. It dispatches the shared reviewer
(wing-commander-shared-pr-reviewer.yml), then reads that reviewer's
CONFIRMED round records (wc_shared_review.confirmed_from_github: the
marker plus its run's artifact, so a forged comment is never memory) and
turns the round that decides the reviewed head into the gate's
disposition: fold open in-scope findings and unmet requirements into
tasks.md, file out-of-scope findings, or report clean, not converging or a
spent budget. Identity is the shared finding id (`F2-1`, `approval-point`)
and the requirement id (`FR-007`); a folded item is written into tasks.md
with its key, so tasks.md itself says which folds are pending (unchecked)
and which were done (checked). The not-converging rules stay in
wc_convergence (evaluate_shared); the budget is wc_shared_review's
(round_state, FINAL_BUDGET).

Subcommands:
  read    the deciding confirmed round at --head-sha, as a JSON file and
          step outputs (review job)
  dispose the disposition of that round against the PR's tasks.md
          (disposition job)
  select  whether a PR the gate stopped may be selected again (select job)
  refusal the pause switch that refused the dispatched round, or "" (report
          job; spec 151 FR-016)
"""
import argparse
import base64
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_shared_review as sr  # noqa: E402
from wc_board_status import _switch_on  # noqa: E402 -- the one switch rule's home
from wc_convergence import diff_fingerprint, evaluate_shared, stored_diff_fingerprint  # noqa: E402
from wc_finding_triage import route, silent_note  # noqa: E402

MAX_FILED = 3
# The one form a folded item takes in tasks.md: its key in brackets right
# after the lead, so a re-raise in other words is still the same fold.
# The old gate's unkeyed lines (`- [ ] Review finding: <title>`) are
# deliberately not read: they carry no shared id, and mapping them by
# title would be the title-and-file identity FR-009 removes and the old
# findings FR-010 never reads. The first moved round may fold such an item
# again under its shared id; implement then finds it already built.
FOLD_LINE_RE = re.compile(
    r"^- \[(?P<mark>[ xX])\] (?:Recurring )?(?:[Rr]eview finding|[Uu]nmet requirement) \[(?P<key>[^\]\s]+)\]")
PURPOSE_KEY = "purpose"
# The verdicts a round at the head is reused for; `incomplete` is not one.
REUSABLE_VERDICTS = ("clean", "findings", "undetermined")


def fold_state(tasks_text):
    """(pending, checked): keys whose fold task is unchecked, and keys
    whose every fold task is checked. A key folded twice (a recurrence) is
    pending while its newest task is open."""
    state = {}
    for line in (tasks_text or "").splitlines():
        m = FOLD_LINE_RE.match(line)
        if m:
            state[m.group("key")] = m.group("mark") == " "
    pending = {k for k, open_ in state.items() if open_}
    return pending, {k for k in state if k not in pending}


def _open(f):
    return isinstance(f, dict) and f.get("status") in sr.OPEN_STATUSES


def open_in_scope(record):
    return [f for f in (record or {}).get("open_set") or [] if _open(f) and f.get("in_scope") is True
            and isinstance(f.get("id"), str) and f["id"]]


def unmet_requirements(record):
    purpose = (record or {}).get("purpose") if isinstance((record or {}).get("purpose"), dict) else {}
    return [str(r) for r in purpose.get("unmet") or [] if isinstance(r, str) and r]


def new_out_of_scope(record):
    """Open out-of-scope findings first raised in this round (F{round}-n),
    the count the review job reports."""
    prefix = "F{0}-".format((record or {}).get("round"))
    return [f for f in (record or {}).get("open_set") or [] if _open(f) and f.get("in_scope") is False
            and str(f.get("id") or "").startswith(prefix)]


_ID_RE = re.compile(r"^F(\d+)-(\d+)$")


def _id_order(f):
    m = _ID_RE.match(str(f.get("id") or ""))
    return (0, int(m.group(1)), int(m.group(2)), "") if m else (1, 0, 0, str(f.get("id") or ""))


def _fileable(record):
    """A round's open out-of-scope findings that triage routes to filing,
    oldest id first."""
    return sorted((f for f in (record or {}).get("open_set") or [] if _open(f) and f.get("in_scope") is False
                   and isinstance(f.get("id"), str) and f["id"] and route(f, False)[0] == "record"),
                  key=_id_order)


def to_file(confirmed, record, already_filed=None):
    """The out-of-scope findings this disposition files: at most MAX_FILED
    of `record`'s fileable findings not filed by an earlier round, so no
    ledger of filed ids is kept, a round's overflow is filed by the next
    round, and a clean, undetermined or stopped round files as a findings
    round does. `record` None (a spent budget) files what the newest
    disposed round left over.

    Which ids are filed is `already_filed` (filed_from_github: the markers
    of the issues that exist), so a finding whose filing step failed or
    never ran is filed by the next round. Only when that read is not given
    is it replayed from the confirmed records (each disposed round, oldest
    first, filed its first MAX_FILED not yet filed)."""
    done = [r for r in confirmed or [] if isinstance(r, dict) and r.get("verdict") in REUSABLE_VERDICTS
            and isinstance(r.get("round"), int)]
    done.sort(key=lambda r: r["round"])
    if record is not None:
        done = [r for r in done if r["round"] < record["round"]]
    elif done:
        record = done[-1]
    if already_filed is not None:
        filed = set(already_filed)
    else:
        filed = set()
        for r in done:
            filed.update(f["id"] for f in [f for f in _fileable(r) if f["id"] not in filed][:MAX_FILED])
    return [f for f in _fileable(record) if f["id"] not in filed][:MAX_FILED]


def _tasks_at(cwd, head, tasks_path):
    """tasks.md's text at `head`, or None when git cannot read it."""
    if not tasks_path or not re.fullmatch(r"[0-9a-f]{40}", str(head or "")):
        return None
    rel = os.path.relpath(tasks_path, cwd) if os.path.isabs(tasks_path) else os.path.normpath(tasks_path)
    if rel == ".." or rel.startswith(".." + os.sep):
        return None
    try:
        proc = subprocess.run(["git", "show", "{0}:{1}".format(head, rel.replace(os.sep, "/"))],
                              cwd=cwd, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.decode("utf-8", "replace") if proc.returncode == 0 else None


def fold_checked_at(head_sha, checked, cwd, tasks_path):
    """For the not-converging rules: the fold keys checked at a round's
    head. The deciding head's are `checked` (the tasks.md read now); an
    earlier round's are read from tasks.md at that round's head, and none
    when git cannot read it, so a fold checked after round r never makes
    round r's open finding a recurrence.

    A head git cannot read (rebase.yml force-pushed it away) returns None,
    never an empty set: wc_convergence.shared_final_rounds then carries the
    round before's fold state forward (checked folds only accumulate, so
    that is a lower bound, never an early recurrence), and the head is
    listed in the returned callable's `unread`, which dispose reports as
    `fold-state-unread` and a warning, so the weakened signal is never
    silent."""
    cache = {head_sha: set(checked)} if head_sha else {}

    def at(head):
        if head not in cache:
            text = _tasks_at(cwd, head, tasks_path)
            cache[head] = fold_state(text)[1] if text is not None else None
            if text is None:
                at.unread.append(head)
        return cache[head]
    at.unread = []
    return at


def read_round(confirmed, head_sha, premove=None):
    """What the review job hands on: the round that decides `head_sha`
    (wc_shared_review.deciding_round), the confirmed records, and the one
    budget check (round_state, kind final, the old gate's rounds counted
    through `premove`).

    Only a round that reached a verdict decides the head (spec 151 FR-005,
    FR-011): an `incomplete` round at the head (its agent job failed, or
    no code run) is not reused, so `found` is false and the review job
    dispatches a new round -- unless that round spent the budget, when the
    PR is handed to a person as `budget-exhausted`. An incomplete round
    still used one of the FINAL_BUDGET rounds."""
    state = sr.round_state(confirmed, kind="final", premove=premove)
    record = sr.deciding_round(confirmed, head_sha)
    if record is not None and record.get("verdict") not in REUSABLE_VERDICTS:
        record = None
    if record is not None:
        verdict = record.get("verdict")
    elif state["spent"]:
        verdict = "budget-exhausted"
    else:
        verdict = None
    return {"record": record, "verdict": verdict, "confirmed": confirmed,
            "rounds_used": state["rounds_used"], "budget": state["budget"], "spent": state["spent"]}


def read_outputs(data):
    """The review job's step outputs. `parse-failed` is true when there is
    nothing to dispose of: no confirmed round at the head, or an
    `incomplete` one -- never read as clean."""
    rec, verdict = data.get("record"), data.get("verdict")
    failed = verdict is None or verdict == "incomplete"
    latest = sr.latest_round(data.get("confirmed") or [])
    return [("found", "true" if rec is not None else "false"),
            ("verdict", verdict or ""),
            ("round", str((rec or latest or {}).get("round") or "")),
            ("rounds-used", str(data.get("rounds_used", ""))),
            ("parse-failed", "true" if failed else "false"),
            ("in-scope-count", str(len(open_in_scope(rec)) + len(unmet_requirements(rec)))),
            ("out-of-scope-count", str(len(new_out_of_scope(rec))))]


def _render(lead, key, title, what, paths):
    lines = ["", "- [ ] {0} [{1}]: {2}".format(lead, key, " ".join(str(title or "(untitled)").split())),
             "", "  {0}".format(" ".join(str(what or "").split()))]
    paths = [p for p in paths if p]
    if paths:
        lines.append("")
        lines.extend("  - {0}".format(p) for p in paths)
    return lines


FILED_LABEL = "found-by:lifecycle-review-gate"
_MARKER = "<!-- wing-commander-lifecycle-review-finding: pr={0} id={1} -->"


def filed_ids(issues, pr_number, bot_login):
    """The shared ids this PR's filed out-of-scope issues carry in their
    marker (`_MARKER`), from issues the gate's bot opened, whatever their
    state: the one record of what was actually filed."""
    head, tail = _MARKER.format(pr_number, "{id}").split("{id}")
    pattern = re.compile(re.escape(head) + r"(\S+?)" + re.escape(tail))
    ids = set()
    for issue in issues or []:
        if not isinstance(issue, dict) or (issue.get("user") or {}).get("login") != bot_login:
            continue
        ids.update(pattern.findall(str(issue.get("body") or "")))
    return ids


def filed_from_github(pr_number, repository, bot_login, gh=None):
    """filed_ids over every issue labelled FILED_LABEL. Raises GhReadError
    when the issues cannot be read, so a failed read is never 'none filed'."""
    pages = (gh or sr._gh_api)(["repos/{0}/issues?labels={1}&state=all&per_page=100".format(
        repository, FILED_LABEL), "--paginate", "--slurp"])
    if pages is None:
        raise sr.GhReadError("the filed out-of-scope issues could not be read")
    flat = [i for page in pages for i in (page if isinstance(page, list) else [page])]
    return filed_ids(flat, pr_number, bot_login)


def _filed(confirmed, rec, pr_number, already_filed=None):
    filed = []
    for f in to_file(confirmed, rec, already_filed):
        marker = _MARKER.format(pr_number, f["id"])
        text = [str(f.get("claim") or f.get("reason") or ""), "", "Evidence:", ""]
        if f.get("file"):
            text.append("- {0}".format(f["file"]))
        note = silent_note(f)
        if note:
            text.extend(["", "How it fails silently: {0}".format(note)])
        body = "\n".join(["Found by the code review of #{0}.".format(pr_number), "", "\n".join(text),
                          "", marker]) + "\n"
        filed.append((" ".join(str(f.get("title") or "(untitled)").split()), body, marker))
    return filed


def dispose(data, tasks_text, pr_number, base, cwd, tasks_path=None, already_filed=None):
    """The disposition of the deciding round. Returns (outputs, section
    lines, filed list of (title, body, marker)). Out-of-scope findings are
    filed whatever the outcome (to_file; `already_filed` is the ids the
    filed issues' markers name, filed_from_github). `tasks_path` (relative
    to `cwd`) lets the not-converging rules read each earlier round's fold
    state at that round's head (fold_checked_at)."""
    out, section = _disposition(data, tasks_text, base, cwd, tasks_path)
    return out, section, _filed(data.get("confirmed") or [], data.get("record"), pr_number, already_filed)


def _disposition(data, tasks_text, base, cwd, tasks_path):
    rec, verdict = data.get("record"), data.get("verdict")
    confirmed = data.get("confirmed") or []
    latest = sr.latest_round(confirmed) or {}
    round_ = (rec or latest).get("round") or 0
    out = {"round": str(round_), "outcome": "", "findings-open": "0", "pending-open": "0",
           "recurrences": ""}
    if verdict == "budget-exhausted":
        # The open count is the newest REVIEWED round's: an `incomplete`
        # round (often the one that spent the budget) reviewed nothing.
        reviewed = sr.latest_reviewed_round(confirmed) or {}
        out.update({"outcome": "budget-exhausted",
                    "findings-open": str(len(open_in_scope(reviewed)) + len(unmet_requirements(reviewed)))})
        return out, []
    if verdict == "undetermined":
        out["outcome"] = "undetermined"
        return out, []
    if verdict == "clean":
        out["outcome"] = "clean"
        return out, []

    pending, checked = fold_state(tasks_text)
    items = [(f["id"], "Review finding", f.get("title"), f.get("claim") or f.get("reason"),
              [f.get("file")]) for f in open_in_scope(rec)]
    items += [(rid, "Unmet requirement", "{0} is not met by this change".format(rid),
               "The final round's purpose question found {0} of the approved spec unmet.".format(rid), [])
              for rid in unmet_requirements(rec)]
    if not items:
        # A negative purpose answer with no finding or requirement named.
        items = [(PURPOSE_KEY, "Review finding", "The change does not do what the approved spec asks",
                  "The final round's purpose answer is negative.", [])]
    waiting = sorted(k for k, *_ in items if k in pending)
    to_fold = [i for i in items if i[0] not in pending]
    recurring = sorted(k for k, *_ in to_fold if k in checked)
    checked_at = fold_checked_at(rec.get("head_sha"), checked, cwd, tasks_path)
    decision = evaluate_shared(confirmed, base, cwd, budget=sr.FINAL_BUDGET, fold_checked=checked_at)
    if checked_at.unread:
        out["fold-state-unread"] = ",".join(h or "(none)" for h in checked_at.unread)
    out["convergence-b64"] = base64.b64encode(json.dumps(decision, sort_keys=True).encode("utf-8")).decode("ascii")
    out["recurrences"] = ",".join(recurring)
    out["pending-open"] = str(len(waiting))
    out["findings-open"] = str(len(items))
    # The stop holds whether or not anything is left to fold: when every
    # open finding already has a pending fold task, another round would
    # only be spent on the same unfixed findings.
    if decision.get("stop") and decision.get("reason") == "not-converging":
        out["outcome"] = "not-converging"
        return out, []
    out["outcome"] = "findings"
    section = []
    if to_fold:
        section.append("## Review Gate Round {0} Findings".format(round_))
        for key, lead, title, what, paths in to_fold:
            section.extend(_render("Recurring " + lead.lower() if key in recurring else lead,
                                   key, title, what, paths))
        summary = "round {0}: {1} finding(s) folded".format(round_, len(to_fold))
        if recurring:
            summary += " ({0} recurring)".format(len(recurring))
        out["fold-summary"] = summary
    return out, section


def select_check(confirmed, stop_outcome, base, head, cwd, premove=None):
    """For a PR the gate stopped: {"spent", "rearmed"}. A spent fixed
    budget is never re-selected; a not-converging stop is re-armed only
    when the PR's own diff moved since the stopped round's (its record's
    diff_fp, else the old gate's stop fingerprint), falling back to the
    moved head when none is stored."""
    state = sr.round_state(confirmed, kind="final", premove=premove)
    if state["spent"]:
        return {"spent": True, "rearmed": False}
    latest = sr.latest_round(confirmed) or {}
    before = stored_diff_fingerprint(latest) or stored_diff_fingerprint(
        {"diff_fp": latest.get("premove_stop_fp") or (premove or {}).get("premove_stop_fp")})
    if stop_outcome != "not-converging" or before is None:
        return {"spent": False, "rearmed": True}
    now = diff_fingerprint(base, head, cwd)
    return {"spent": False, "rearmed": now is None or now != before}


SHARED_SWITCH = "WING_COMMANDER_SHARED_REVIEWER_PAUSED"
GATE_SWITCH = "WING_COMMANDER_LIFECYCLE_REVIEW_GATE_PAUSED"


def paused_refusal(found, conclusion, shared_paused, gate_paused):
    """The switch that refused this run's final round, or "" (spec 151
    FR-016). A switch set after the review job's own pause check still
    reaches the dispatched shared run, whose guard/prepare refuses the
    round: the run succeeds and writes no record. Read in a job that starts
    after that run (`report`, whose `vars` are read at its own start), no
    confirmed round at the head, a successful shared run and a switch now
    on is that refusal: paused, never a failed round. A run that failed,
    or a missing round with both switches off, stays a failure."""
    if str(found) == "true" or conclusion != "success":
        return ""
    if _switch_on(shared_paused):
        return SHARED_SWITCH
    if _switch_on(gate_paused):
        return GATE_SWITCH
    return ""


def _confirmed(args, stopped=False):
    """(confirmed shared records, pre-move state): the same two reads the
    shared reviewer's `state` command makes, so the gate's budget is its."""
    run_token = os.environ.get("RUN_TOKEN") or ""
    if not run_token:
        raise sr.GhReadError("RUN_TOKEN is not set; cannot read the shared rounds' runs")
    confirmed = sr.confirmed_from_github(args.pr, args.bot_login, args.default_branch, args.repository,
                                         sr._gh_api, lambda a: sr._gh_api(a, token=run_token),
                                         lambda a: sr._gh_zip(a, token=run_token))
    return confirmed, sr.premove_from_github(args.pr, args.bot_login, args.repository, confirmed,
                                             stopped=stopped)


def _write_outputs(path, pairs):
    if not path:
        return
    with open(path, "a", encoding="utf-8") as fh:
        for k, v in pairs:
            fh.write("{0}={1}\n".format(k, str(v).replace("\n", " ")))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("read", "select"):
        p = sub.add_parser(name)
        p.add_argument("--pr", required=True); p.add_argument("--bot-login", required=True)
        p.add_argument("--default-branch", required=True); p.add_argument("--repository", required=True)
        p.add_argument("--head-sha", required=True)
    sub.choices["read"].add_argument("--out", required=True)
    sub.choices["select"].add_argument("--stop-outcome", default="")
    sub.choices["select"].add_argument("--base", default="origin/main")
    r = sub.add_parser("refusal")
    r.add_argument("--found", default=""); r.add_argument("--conclusion", default="")
    r.add_argument("--shared-paused", default=""); r.add_argument("--gate-paused", default="")
    d = sub.add_parser("dispose")
    d.add_argument("--round-file", required=True); d.add_argument("--tasks", required=True)
    d.add_argument("--pr", required=True); d.add_argument("--base", default="origin/main")
    d.add_argument("--section-out", required=True); d.add_argument("--oos-dir", required=True)
    d.add_argument("--repository", default=""); d.add_argument("--bot-login", default="")
    args = parser.parse_args(argv)
    gh_out = os.environ.get("GITHUB_OUTPUT", "")
    if args.cmd == "refusal":
        print(paused_refusal(args.found, args.conclusion, args.shared_paused, args.gate_paused))
        return 0
    try:
        if args.cmd == "read":
            confirmed, premove = _confirmed(args)
            data = read_round(confirmed, args.head_sha, premove)
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            pairs = read_outputs(data)
            _write_outputs(gh_out, pairs)
            print(json.dumps(dict(pairs)))
            return 0
        if args.cmd == "select":
            confirmed, premove = _confirmed(args, stopped=args.stop_outcome == "not-converging")
            print(json.dumps(select_check(confirmed, args.stop_outcome, args.base, args.head_sha,
                                          os.getcwd(), premove)))
            return 0
    except sr.GhReadError as exc:
        print("wc_lifecycle_final_round: {0}".format(exc), file=sys.stderr)
        return 1
    with open(args.round_file, encoding="utf-8") as fh:
        data = json.load(fh)
    try:
        with open(args.tasks, encoding="utf-8") as fh:
            tasks_text = fh.read()
    except OSError as exc:
        # Nothing read as pending: every open item is folded, so a fold
        # still waiting is folded twice rather than a recurrence missed.
        print("::warning::tasks.md unreadable ({0}); no fold read as pending".format(exc))
        tasks_text = ""
    already = None
    if args.repository and args.bot_login:
        try:
            already = filed_from_github(args.pr, args.repository, args.bot_login)
        except sr.GhReadError as exc:
            print("::warning::filed out-of-scope findings unreadable ({0}); replaying earlier rounds' "
                  "filing from their records instead".format(exc))
    outputs, section, filed = dispose(data, tasks_text, args.pr, args.base, os.getcwd(), tasks_path=args.tasks,
                                      already_filed=already)
    if outputs.get("fold-state-unread"):
        print("::warning::tasks.md unreadable at earlier round head(s) {0}; their fold state is carried "
              "from the round before, so a recurrence there may go uncounted".format(outputs["fold-state-unread"]))
    with open(args.section_out, "w", encoding="utf-8") as fh:
        if section:
            fh.write("\n".join(section) + "\n")
    os.makedirs(args.oos_dir, exist_ok=True)
    pairs = sorted(outputs.items())
    for i, (title, body, marker) in enumerate(filed):
        with open(os.path.join(args.oos_dir, "oos-{0}.md".format(i)), "w", encoding="utf-8") as fh:
            fh.write(body)
        pairs += [("oos-{0}-title".format(i), title), ("oos-{0}-marker".format(i), marker)]
    _write_outputs(gh_out, pairs)
    print(json.dumps(outputs, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

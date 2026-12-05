#!/usr/bin/env python3
"""Decision logic for red-main-handoff.yml (specs/140-red-main-board-handoff).

Every decision the workflow makes lives here and only here (CLAUDE.md "Shared
logic has exactly one home"): what to do with a finished gate-suite run on the
default branch, which gates a red run names, which merges are suspects, and how
the one open `red-main` issue's managed block is rendered and merged. The
composite `.github/actions/red-main-handoff` only makes the `gh` calls this
script's answers call for. Run text (job and step names) is rendered as data
into the issue body and is never executed.

Subcommands (JSON on stdin, JSON or one word on stdout):
  decide   {event, head_branch, run_attempt, conclusion}   -> action word
  outcome  {run, rerun_started, open_issue}                -> outcome object
  body     {open_body, jobs, run_url, head, last_green_head, commits}
                                                           -> {title, body, gates}
  evidence {labels, body, latest_run, jobs}                -> red_main close evidence
  jobs     [the run's paginated jobs listing, page by page] -> [job, ...]
           (the one home of the job listing: pages are concatenated objects)
  latest-run [`gh run list --json ...,event,headBranch` array] -> the newest
           default-branch run as JSON, or nothing (a pull-request run is
           never one: DEFAULT_BRANCH_EVENTS below is the one allow-list)
Exit is 0 for every decision (ignored and passed runs included); non-zero only
for a malformed input, which is a tool fault and must be loud.
"""
import json
import re
import sys

DEFAULT_BRANCH = "main"
HELD_LABEL = "board:stalled"

BEGIN = "<!-- red-main-handoff:begin -->"
END = "<!-- red-main-handoff:end -->"
NO_GREEN = "no earlier green run found"
FORWARD_ONLY = ("Forward-only: this item records the red run(s) above. It is closed "
                "only when the latest default-branch suite run is green for every gate listed.")

_GATE_STEP_RE = re.compile(r"^\s*Gate\s+(\d+)\b", re.IGNORECASE)
_FAILED = {"failure", "timed_out", "startup_failure"}
NO_FAILED_JOB = "step:(unknown) / (no failed job found)"
# FR-001's default-branch triggers. A pull-request run is never one (FR-004),
# even when its head branch is named `main` (a fork's `main`, say): the
# workflow_run `branches:` filter and head_branch match that run too, so the
# triggering event is what tells them apart. A missing event is not trusted.
DEFAULT_BRANCH_EVENTS = {"push", "schedule", "workflow_dispatch"}


def decide(run):
    """FR-001..FR-004. Action = f(event, head_branch, run_attempt, conclusion)."""
    if (run.get("head_branch") or "") != DEFAULT_BRANCH:
        return "ignore"
    if run.get("event") not in DEFAULT_BRANCH_EVENTS:
        return "ignore"
    conclusion = run.get("conclusion")
    attempt = int(run.get("run_attempt") or 1)
    if conclusion in _FAILED:
        return "rerun" if attempt <= 1 else "confirmed-red"
    if conclusion == "success" and attempt >= 2:
        return "passed-on-rerun"
    return "ignore"


def outcome(run, rerun_started=None, open_issue=None):
    """The one summary word (FR-014) and the effects it carries.

    `rerun_started` is whether the re-run request was accepted (only read for
    a `rerun` action); `open_issue` is the open `red-main` issue
    ({"number", "labels": [names]}) or None."""
    action = decide(run)
    result = {"summary": "ignored", "rerun": False, "file": False, "update": False,
              "dispatch": False}
    if action == "rerun":
        if rerun_started:
            result.update(summary="rerun", rerun=True)
        else:
            result["summary"] = "not-confirmed"
    elif action == "passed-on-rerun":
        result["summary"] = "passed-on-rerun"
    elif action == "confirmed-red":
        if open_issue is None:
            result.update(summary="filed", file=True, dispatch=True)
        elif HELD_LABEL in (open_issue.get("labels") or []):
            result.update(summary="updated-held", update=True)
        else:
            result.update(summary="updated", update=True, dispatch=True)
    return result


def _name(text, fallback):
    """A run's job or step name as the managed block stores it: one line,
    whitespace collapsed, so parse() reads back exactly what was rendered and
    a stored entry matches the same gate reported by a later run."""
    return " ".join((text or "").split()) or fallback


def _entry(job_name, step_name):
    match = _GATE_STEP_RE.match(step_name)
    return ("gate:Gate " + match.group(1) if match
            else "step:{0} / {1}".format(job_name, step_name))


def gates_from_jobs(jobs):
    """Failed gates of a run, never empty (FR-005). A failed step whose name
    starts `Gate N` is `gate:Gate N`; any other failed step is
    `step:<job> / <step>`; a failed job with no failed step is
    `step:<job> / (job)`; a run with no failed job at all is
    `step:(unknown) / (no failed job found)`."""
    gates = []
    for job in jobs or []:
        job_name = _name(job.get("name"), "(unnamed job)")
        failed_steps = [s for s in job.get("steps") or [] if s.get("conclusion") in _FAILED]
        for step in failed_steps:
            gates.append(_entry(job_name, _name(step.get("name"), "(unnamed step)")))
        if not failed_steps and job.get("conclusion") in _FAILED:
            gates.append("step:{0} / (job)".format(job_name))
    gates = list(dict.fromkeys(gates))
    return gates or [NO_FAILED_JOB]


def passed_gates(jobs):
    """Entries a run shows as having run and passed: a step that concluded
    `success`, or a job that did (its `(job)` entry). A skipped, cancelled or
    never-run gate is not in it."""
    passed = []
    for job in jobs or []:
        job_name = _name(job.get("name"), "(unnamed job)")
        if job.get("conclusion") == "success":
            passed.append("step:{0} / (job)".format(job_name))
        for step in job.get("steps") or []:
            if step.get("conclusion") == "success":
                passed.append(_entry(job_name, _name(step.get("name"), "(unnamed step)")))
    return list(dict.fromkeys(passed))


def latest_run(runs):
    """The newest run in `runs` (newest first, as `gh run list` gives them)
    started by a default-branch event on the default branch, or None. A
    pull-request run from a branch named `main` (a fork's) is never one."""
    for run in runs or []:
        if run.get("event") not in DEFAULT_BRANCH_EVENTS:
            continue
        if run.get("headBranch", DEFAULT_BRANCH) != DEFAULT_BRANCH:
            continue
        return run
    return None


def suspects(head, last_green_head, commits):
    """`commits` is main's history, newest first. The suspect is the head;
    since-last-green lists the head and every commit after the last green
    head up to it (commits that landed after the head are not suspects), or
    None ("no earlier green run found") when either is not in `commits` or
    the last green is not older than the head."""
    commits = list(commits or [])
    since = None
    if head and last_green_head and head in commits and last_green_head in commits:
        start, stop = commits.index(head), commits.index(last_green_head)
        if start < stop:
            since = commits[start:stop]
    return {"suspect": head, "since_last_green": since}


def render(state):
    """The managed block for `state` ({gates, runs, suspects, since_last_green})."""
    since = state.get("since_last_green")
    lines = [BEGIN, "gates:"]
    lines += ["- " + g for g in state.get("gates") or []]
    lines.append("runs:")
    lines += ["- " + r for r in state.get("runs") or []]
    lines.append("suspect: " + ", ".join(state.get("suspects") or []))
    lines.append("since-last-green: " + (", ".join(since) if since else NO_GREEN))
    lines += ["", FORWARD_ONLY, END]
    return "\n".join(lines)


def parse(body):
    """The managed block of `body` as a state dict (empty state if absent)."""
    state = {"gates": [], "runs": [], "suspects": [], "since_last_green": None}
    text = body or ""
    start, end = text.find(BEGIN), text.find(END)
    if start < 0 or end < start:
        return state
    section = None
    for line in text[start + len(BEGIN):end].splitlines():
        line = line.rstrip()
        if line in ("gates:", "runs:"):
            section = line[:-1]
        elif line.startswith("- ") and section:
            state[section].append(line[2:])
        elif line.startswith("suspect:"):
            section = None
            state["suspects"] = [s.strip() for s in line[len("suspect:"):].split(",") if s.strip()]
        elif line.startswith("since-last-green:"):
            section = None
            value = line[len("since-last-green:"):].strip()
            state["since_last_green"] = (None if not value or value == NO_GREEN
                                         else [s.strip() for s in value.split(",") if s.strip()])
        else:
            section = None
    return state


def _union(*lists):
    return list(dict.fromkeys(item for items in lists for item in items or []))


def merge(open_body, new_state):
    """FR-012: set-union of gates, runs and suspects with the open item's block,
    so a later red run adds to the one item and never drops what it recorded."""
    old = parse(open_body)
    if old["since_last_green"] is None and new_state.get("since_last_green") is None:
        since = None
    else:
        since = _union(old["since_last_green"], new_state.get("since_last_green")) or None
    return {
        "gates": _union(old["gates"], new_state.get("gates")),
        "runs": _union(old["runs"], new_state.get("runs")),
        "suspects": _union(old["suspects"], new_state.get("suspects")),
        "since_last_green": since,
    }


def title_for(gates):
    names = [g.split(":", 1)[1] for g in gates]
    # GitHub rejects titles over 256 characters; the body keeps the full list.
    shown = ", ".join(names[:3])
    if len(names) > 3:
        shown += " +{0} more".format(len(names) - 3)
    return ("Default branch is red: " + shown)[:250]


def build_body(payload):
    """The `body` subcommand: new_state from the run, merged with an open body."""
    sus = suspects(payload.get("head"), payload.get("last_green_head"), payload.get("commits"))
    new_state = {
        "gates": gates_from_jobs(payload.get("jobs")),
        "runs": [payload["run_url"]] if payload.get("run_url") else [],
        "suspects": [sus["suspect"]] if sus["suspect"] else [],
        "since_last_green": sus["since_last_green"],
    }
    state = merge(payload.get("open_body"), new_state)
    return {"title": title_for(state["gates"]), "body": render(state), "gates": state["gates"]}


def close_evidence(payload):
    """The `evidence` subcommand (FR-011): the `issue["red_main"]` board_triage's
    `red_main_green` ground reads. {labels, body, latest_run: {url, conclusion},
    jobs} -> {} for an issue not labelled `red-main`, else {gates, latest_run:
    {url, conclusion, failed_gates}}. `jobs` are the latest run's jobs; an absent
    run stays absent so an unreadable run never closes the item.

    A listed gate is green only if the run shows it ran and passed
    (passed_gates): one that was skipped, cancelled or never ran is reported
    in failed_gates, so it never reads as green. A failure on the run's first
    attempt is not evidence either (`unconfirmed`): FR-002 re-runs it."""
    if "red-main" not in (payload.get("labels") or []):
        return {}
    run = payload.get("latest_run") or {}
    gates = parse(payload.get("body"))["gates"]
    conclusion = run.get("conclusion")
    if conclusion == "failure" and int(run.get("attempt") or 1) < 2:
        conclusion = "unconfirmed"
    latest = {"url": run.get("url"), "conclusion": conclusion, "failed_gates": []}
    if conclusion in ("success", "failure"):
        jobs = payload.get("jobs")
        failed = gates_from_jobs(jobs) if conclusion == "failure" else []
        passed = set(passed_gates(jobs))
        if conclusion == "success":
            passed.add(NO_FAILED_JOB)
        failed += [g for g in gates if g not in passed]
        latest["failed_gates"] = list(dict.fromkeys(failed))
    return {"gates": gates, "latest_run": latest}


def jobs_from_pages(text):
    """Every job of a run from the paginated jobs listing, which is
    one `{"total_count", "jobs": [...]}` object per page, concatenated."""
    decoder, jobs, pos = json.JSONDecoder(), [], 0
    text = text or ""
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            return jobs
        page, pos = decoder.raw_decode(text, pos)
        jobs += page["jobs"]


def main(argv):
    commands = ("decide", "outcome", "body", "evidence", "latest-run", "jobs", "gates")
    if len(argv) != 2 or argv[1] not in commands:
        print("usage: red_main_handoff.py {0} < input.json".format("|".join(commands)),
              file=sys.stderr)
        return 2
    if argv[1] == "jobs":
        text = sys.stdin.read()
        if not text.strip():
            print("red_main_handoff.py jobs: no pages on stdin", file=sys.stderr)
            return 1
        print(json.dumps(jobs_from_pages(text)))
        return 0
    payload = json.load(sys.stdin)
    if argv[1] == "latest-run":
        run = latest_run(payload)
        if run is not None:
            print(json.dumps(run))
    elif argv[1] == "gates":
        # {body} (an issue, as `gh issue view --json body`) -> its gates: entries.
        print(json.dumps(parse(payload.get("body"))["gates"]))
    elif argv[1] == "evidence":
        print(json.dumps(close_evidence(payload)))
    elif argv[1] == "decide":
        print(decide(payload))
    elif argv[1] == "outcome":
        print(json.dumps(outcome(payload.get("run") or {}, payload.get("rerun_started"),
                                 payload.get("open_issue"))))
    else:
        print(json.dumps(build_body(payload)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

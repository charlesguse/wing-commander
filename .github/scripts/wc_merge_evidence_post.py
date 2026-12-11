#!/usr/bin/env python3
"""Post the merge-evidence status (specs/147-merge-verdict-check, FR-008,
FR-010, FR-011, FR-014; contracts/merge-evidence-status.md).

WHY THIS EXISTS
---------------
The `post` job of wing-commander-merge-evidence-status.yml is the only job
that holds the posting App's credential. It reads `post-plan.json`, which the
read-only `verdicts` job derived from pull-request data, as DATA: it validates
the schema, drops a malformed entry, re-reads each head and acts only on a head
that is still current. Its one write is a commit status named
`wc_merge_evidence.STATUS_CONTEXT`, in state `success` or `failure` only
(never `pending`, never `error`), from the posting identity:

| prior status of the name on the head, from this identity | verdict | action |
| none      | pass     | post success |
| none      | not pass | nothing |
| success   | pass     | nothing |
| success   | not pass | post failure (description: the first unmet) |
| failure   | pass     | post success |
| failure   | not pass | nothing |

"Not pass" is `unmet` and `no-verdict` alike (FR-010: no verdict leaves no
passing status). A success is revoked even when the read failed for a
transient reason; the next run that reads a pass posts success again.

A status of the name from any other identity is ignored (research D6).

FAILING LOUDLY
--------------
A run that could not do its job fails; it never ends green having quietly
done less. The poster still acts on every entry it can, then exits 1 when any
of these happened: the plan was unreadable or not schema 1, an entry was
malformed, a head or its statuses could not be read, or a post was refused.
It refuses to start at all, posting nothing, without a token (no other token
stands in for the App's) or without the App's slug (with no slug it cannot
tell its own earlier `success` from anyone else's, so it could never revoke
one). A head that moved since the plan is not a failure: the next run reads
the new head.

Every run writes a report: `--report` (JSON) and the same table as Markdown
beside it, and appends that table to the job summary ($GITHUB_STEP_SUMMARY)
when Actions sets it. The workflow uploads both, with the plan, as the
`merge-evidence-status-report` artifact.

    python3 -I wc_merge_evidence_post.py --plan post-plan.json --app-slug SLUG --report post-report.json
    python3 -I wc_merge_evidence_post.py summarize-plan --plan post-plan.json
    python3 -I wc_merge_evidence_post.py check-setup --plan post-plan.json --report post-report.json
    python3 -I wc_merge_evidence_post.py explain-mint-failure --plan post-plan.json --report post-report.json

check-setup reads APP_CLIENT_ID and APP_PRIVATE_KEY_SET. When it fails, and
when the token could not be minted, the same report is written (refused,
no rows) so the artifact exists for those runs too.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_merge_evidence import (  # noqa: E402
    POST_PLAN_OUTCOMES, STATUS_CONTEXT, STATUS_ENVIRONMENT, STATUS_KILL_SWITCH)

STATES = ("success", "failure")
DESCRIPTION_LIMIT = 140
_HEAD_RE = re.compile(r"\A[0-9a-f]{40}\Z")
_ENTRY_KEYS = {"pr", "head", "outcome", "first_unmet"}
PASS_DESCRIPTION = "the merge-evidence verdict passes for this head"


def validate_plan(plan):
    """(entries, problems): the plan's whole entries and one line per thing
    skipped. A plan that is not schema 1 yields no entries."""
    if not isinstance(plan, dict) or plan.get("schema") != 1 or not isinstance(plan.get("entries"), list):
        return [], ["the plan is not a schema 1 object with an entries list"]
    entries, problems = [], []
    for index, entry in enumerate(plan["entries"]):
        where = "entry {0}".format(index)
        if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
            problems.append("{0}: not exactly {1}".format(where, sorted(_ENTRY_KEYS)))
        elif not isinstance(entry["pr"], int) or isinstance(entry["pr"], bool) or entry["pr"] <= 0:
            problems.append("{0}: pr is not a positive integer".format(where))
        elif not isinstance(entry["head"], str) or not _HEAD_RE.match(entry["head"]):
            problems.append("{0}: head is not a 40-hex sha".format(where))
        elif entry["outcome"] not in POST_PLAN_OUTCOMES:
            problems.append("{0}: outcome {1!r} is unknown".format(where, entry["outcome"]))
        elif not (entry["first_unmet"] is None or isinstance(entry["first_unmet"], str)):
            problems.append("{0}: first_unmet is neither null nor a name".format(where))
        else:
            entries.append(entry)
    return entries, problems


def action_for(prior, outcome):
    """The state to post, or None: the table in the module docstring."""
    if outcome == "pass":
        return None if prior == "success" else "success"
    # unmet and no-verdict alike: a success already posted is revoked, so a
    # verdict that stays unreadable never leaves a passing status (FR-010).
    return "failure" if prior == "success" else None


def describe(state, first_unmet):
    text = PASS_DESCRIPTION if state == "success" else "merge-evidence: {0}".format(first_unmet or "no passing verdict")
    return text[:DESCRIPTION_LIMIT]


def _same_identity(login, slug):
    def norm(value):
        value = (value or "").strip().lower()
        return value[:-len("[bot]")] if value.endswith("[bot]") else value
    return bool(slug) and norm(login) == norm(slug)


def prior_state(statuses, slug):
    """The newest status of STATUS_CONTEXT created by the posting identity
    (GitHub lists a commit's statuses newest first), else None."""
    for status in statuses or []:
        if status.get("context") == STATUS_CONTEXT and _same_identity((status.get("creator") or {}).get("login"), slug):
            return status.get("state") if status.get("state") in STATES else None
    return None


def run_post(entries, slug, read_head, read_statuses, post_status, log=print, results=None):
    """Act on each entry whose head is still current. The three reads/writes
    are passed in, so a test never reaches GitHub. Returns one result per
    entry: the entry plus `prior`, `action` (one of ACTIONS) and `detail`.
    A result whose action is `problem` fails the run (see main).

    Results are appended to `results` (when given) as each entry starts, so a
    caller that catches an unexpected error still has every row acted on so
    far; the entry it stopped at reads `problem`, never `no change`."""
    results = [] if results is None else results
    for entry in entries:
        pr, head = entry["pr"], entry["head"]
        result = dict(entry, prior=None, action="problem", detail=STOPPED_HERE)
        results.append(result)
        current = read_head(pr)
        if current is None:
            result.update(action="problem", detail="could not read the pull request's head")
            log("::error::merge-evidence-post: #{0}: could not read the pull request's head; skipped".format(pr))
            continue
        if current != head:
            result.update(action="skipped: head moved", detail="head is now {0}".format(current[:12]))
            log("merge-evidence-post: #{0}: head is {1}, the plan named {2}; skipped".format(
                pr, current[:12], head[:12]))
            continue
        try:
            statuses = read_statuses(head)
        except (subprocess.CalledProcessError, ValueError) as exc:
            result.update(action="problem", detail="could not read the head's statuses")
            log("::error::merge-evidence-post: #{0}: could not read the head's statuses ({1}); skipped".format(
                pr, _why(exc)))
            continue
        result["prior"] = prior_state(statuses, slug)
        state = action_for(result["prior"], entry["outcome"])
        if state is None:
            result.update(action="no change", detail="")
            continue
        if state not in STATES:
            raise ValueError("refusing to post state {0!r}".format(state))
        try:
            post_status(head, state, describe(state, entry["first_unmet"]))
        except subprocess.CalledProcessError as exc:
            result.update(action="problem", detail="posting {0} was refused".format(state))
            log("::error::merge-evidence-post: #{0}: posting {1} on {2} was refused ({3})".format(
                pr, state, head[:12], _why(exc)))
            continue
        # Clears STOPPED_HERE, which stands only for a row a crash cut short.
        result.update(action="posted " + state, detail="")
        log("merge-evidence-post: #{0}: posted {1} on {2}".format(pr, state, head[:12]))
    return results


STOPPED_HERE = "the poster stopped at an unexpected error on this entry"
ACTIONS = ("posted success", "posted failure", "no change", "skipped: head moved", "problem")
REPORT_ARTIFACT = "merge-evidence-status-report"
SETUP_DOC = "docs/setup.md, section 6"


def _why(exc):
    """One line from a failed gh call: its stderr's last line, else the
    exception. Never the token: gh does not echo it."""
    lines = (getattr(exc, "stderr", None) or "").strip().splitlines()
    return lines[-1] if lines else str(exc)


def _cell(value):
    return str(value).replace("|", "\\|").replace("\n", " ") if value not in (None, "") else "-"


def plan_markdown(plan, entries, problems):
    """The verdicts job's summary: what the plan says for each open PR."""
    counts = {outcome: sum(1 for e in entries if e["outcome"] == outcome) for outcome in POST_PLAN_OUTCOMES}
    listed = len(plan["entries"]) if isinstance(plan, dict) else 0
    lines = ["## Merge-evidence verdicts", ""]
    if isinstance(plan, dict):
        # Counted from the plan's own list, so a malformed entry is still an
        # open pull request here, never "no open pull request".
        lines.append("Computed {0} for `{1}`: {2} open pull request(s); {3} pass, {4} unmet, {5} no verdict, "
                     "{6} malformed.".format(
                         plan.get("computed_at") or "at an unknown time", plan.get("default_branch") or "?", listed,
                         counts["pass"], counts["unmet"], counts["no-verdict"], listed - len(entries)))
    lines.append("")
    if entries:
        lines += ["| PR | Head | Verdict | First unmet |", "|---|---|---|---|"]
        for e in entries:
            lines.append("| #{0} | `{1}` | {2} | {3} |".format(e["pr"], e["head"][:12], e["outcome"],
                                                             _cell(e["first_unmet"])))
    elif plan is None:
        lines.append("The plan could not be read, or is not a schema 1 plan, so nothing in it can be summarized.")
    elif listed:
        lines.append("No entry in the plan could be read; see the plan problems below.")
    else:
        lines.append("No open pull request into the default branch.")
    if problems:
        lines += ["", "**Plan problems:**", ""] + ["- {0}".format(_cell(p)) for p in problems]
    return "\n".join(lines) + "\n"


def report_markdown(report):
    """The post job's summary: one row per plan entry, then every problem."""
    results, problems = report["results"], report["problems"]
    posted = sum(1 for r in results if r["action"].startswith("posted "))
    lines = ["## Merge-evidence status", ""]
    if problems and report.get("refused"):
        lines += ["**Failed:** {0} problem(s); see below. The run stopped before acting on any entry, so "
                  "nothing was read or posted.".format(len(problems)), ""]
    elif problems and report.get("crashed"):
        lines += ["**Failed:** {0} problem(s); see below. The poster stopped at an unexpected error, so the "
                  "plan entries after the last row below were not acted on.".format(len(problems)), ""]
    elif problems:
        lines += ["**Failed:** {0} problem(s); see below. Every entry that could be read was still "
                  "acted on.".format(len(problems)), ""]
    listed = report.get("plan_entries")
    lines.append("Posting identity `{0}`; plan computed {1} for `{2}`; {3} plan entries, {4} status(es) posted.".format(
        report.get("app_slug") or "?", report.get("plan_computed_at") or "at an unknown time",
        report.get("default_branch") or "?", "?" if listed is None else listed, posted))
    lines.append("")
    if results:
        lines += ["| PR | Head | Verdict | First unmet | Prior status (this App) | Action | Detail |",
                  "|---|---|---|---|---|---|---|"]
        for r in results:
            lines.append("| #{0} | `{1}` | {2} | {3} | {4} | {5} | {6} |".format(
                r["pr"], r["head"][:12], r["outcome"], _cell(r["first_unmet"]), _cell(r["prior"]),
                r["action"], _cell(r["detail"])))
    if problems:
        lines += ["", "**Problems:**", ""] + ["- {0}".format(_cell(p)) for p in problems]
    if report.get("note"):
        lines += ["", report["note"]]
    lines += ["", "The `{0}` artifact holds this table as `post-report.md`, the same as JSON in "
              "`post-report.json`, and the plan it read.".format(REPORT_ARTIFACT)]
    return "\n".join(lines) + "\n"


def _append_summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text + "\n")


def check_setup(environ=None):
    """The App's two settings, read before the token step so a missing one
    names itself. `APP_PRIVATE_KEY_SET` is the workflow's
    `secrets.X != ''`, so the key itself never reaches this process.
    Returns the problem lines; none means both are set."""
    environ = os.environ if environ is None else environ
    problems = []
    if not (environ.get("APP_CLIENT_ID") or "").strip():
        problems.append("the variable WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_CLIENT_ID is unset or empty in the "
                        "`{0}` environment".format(STATUS_ENVIRONMENT))
    if environ.get("APP_PRIVATE_KEY_SET") != "true":
        problems.append("the secret WING_COMMANDER_MERGE_EVIDENCE_STATUS_APP_PRIVATE_KEY is unset or empty in the "
                        "`{0}` environment".format(STATUS_ENVIRONMENT))
    return problems


def setup_markdown(problems):
    lines = ["## Merge-evidence status: the posting App is not set up", "",
             "Nothing was posted, and no other token stands in for the App's. Fix:", ""]
    lines += ["- {0}".format(p) for p in problems]
    lines += ["", SETUP_FIX]
    return "\n".join(lines) + "\n"


SETUP_FIX = ("Create the App (Commit statuses: Read and write, nothing else), install it on this repository, "
             "and store its client id and private key in the `{0}` environment ({1}). To stop these runs "
             "meanwhile, set the repository variable {2} to `true`.".format(
                 STATUS_ENVIRONMENT, SETUP_DOC, STATUS_KILL_SWITCH))


MINT_FAILURE = ("The posting App's token could not be minted, so nothing was posted and no other token stood in. "
                "Its client id and key are both set, so the likely causes are: the key does not belong to that "
                "client id (a rotated or pasted-wrong key), the App is not installed on this repository, the "
                "App lacks Commit statuses: Read and write, or GitHub's API failed for a while (check "
                "githubstatus.com; the next run retries). The token step's log above has GitHub's own words. "
                "See " + SETUP_DOC + ".")


def _load_plan(path):
    """(plan, entries, problems); plan is None when the file is unreadable."""
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, [], ["the plan {0} is unreadable ({1})".format(path, exc)]
    entries, problems = validate_plan(plan)
    if not isinstance(plan, dict) or plan.get("schema") != 1 or not isinstance(plan.get("entries"), list):
        # Rejected whole: read like an unreadable plan, never as "no open
        # pull request" or as a partial run.
        return None, [], problems
    return plan, entries, problems


def write_report(report, path, summary=True):
    """`path` (JSON) and its .md sibling, then (unless `summary` is false)
    the job summary."""
    text = report_markdown(report)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, sort_keys=True, indent=1)
            fh.write("\n")
        with open(os.path.splitext(path)[0] + ".md", "w", encoding="utf-8") as fh:
            fh.write(text)
    if summary:
        _append_summary(text)


def _base_report(plan, slug):
    return {"schema": 1, "app_slug": slug or None, "results": [], "problems": [],
            "plan_computed_at": plan.get("computed_at") if isinstance(plan, dict) else None,
            "default_branch": plan.get("default_branch") if isinstance(plan, dict) else None,
            # The plan's own count, malformed entries included: never the
            # rows acted on, which a refusal or a crash cuts short.
            "plan_entries": len(plan["entries"]) if isinstance(plan, dict) else None}


def write_refusal_report(plan_path, report_path, problems, note):
    """The report for a run stopped before the post step (setup or token):
    refused, no rows, so the artifact exists for that run too. Its own
    failure is annotated, never raised: the step already says why it failed."""
    if not report_path:
        return
    try:
        plan = _load_plan(plan_path)[0] if plan_path else None
        report = dict(_base_report(plan, None), refused=True, problems=list(problems), note=note)
        write_report(report, report_path, summary=False)
    except Exception as exc:  # noqa: BLE001
        print("::error::merge-evidence-post: the report could not be written ({0}: {1})".format(
            type(exc).__name__, exc))


def _gh(args):
    return subprocess.run(["gh"] + args, capture_output=True, text=True, check=True).stdout


def main(argv=None, gh=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("command", nargs="?", default="post",
                        choices=("post", "summarize-plan", "check-setup", "explain-mint-failure"))
    parser.add_argument("--plan")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--app-slug", default="")
    parser.add_argument("--report", help="write the report here (JSON) and as Markdown beside it")
    args = parser.parse_args(argv)
    gh = gh or _gh

    if args.command == "check-setup":
        problems = check_setup()
        if not problems:
            print("merge-evidence-post: the posting App's client id and key are both set")
            return 0
        for line in problems:
            print("::error title=Posting App not set up::merge-evidence-post: {0} ({1})".format(line, SETUP_DOC))
        _append_summary(setup_markdown(problems))
        write_refusal_report(args.plan, args.report, problems, SETUP_FIX)
        return 1
    if args.command == "explain-mint-failure":
        print("::error title=Posting App token not minted::merge-evidence-post: " + MINT_FAILURE)
        _append_summary("## Merge-evidence status: the posting App's token could not be minted\n\n" + MINT_FAILURE + "\n")
        write_refusal_report(args.plan, args.report, ["the posting App's token could not be minted"], MINT_FAILURE)
        return 0
    if not args.plan:
        parser.error("--plan is required")
    plan, entries, problems = _load_plan(args.plan)
    if args.command == "summarize-plan":
        # Annotates, never fails: a failed `verdicts` job skips `post` (needs:
        # verdicts), and then not one entry is posted or revoked. The poster
        # re-validates the same plan, acts on every whole entry and fails then.
        for line in problems:
            print("::error::merge-evidence-post: {0}".format(line))
        try:
            _append_summary(plan_markdown(plan, entries, problems))
        except Exception as exc:  # noqa: BLE001 -- a summary must never skip `post`
            print("::error::merge-evidence-post: the plan summary could not be written ({0}: {1})".format(
                type(exc).__name__, exc))
        return 0

    report = dict(_base_report(plan, args.app_slug), problems=list(problems))
    refusals = []
    if not (args.app_slug or "").strip():
        refusals.append("no --app-slug: without the posting App's slug the poster cannot tell its own earlier "
                        "success from another identity's, so it could never revoke one")
    if not os.environ.get("GH_TOKEN"):
        refusals.append("GH_TOKEN is empty: the posting App's token did not reach the step, and no other token "
                        "stands in for it")
    if plan is None or refusals:
        report["refused"] = True
        report["problems"] += refusals
        for line in report["problems"]:
            print("::error::merge-evidence-post: {0}; nothing is posted".format(line))
        write_report(report, args.report)
        return 1
    for line in problems:
        print("::error::merge-evidence-post: skipped: {0}".format(line))
    repo = args.repo

    def read_head(pr):
        try:
            data = json.loads(gh(["api", "repos/{0}/pulls/{1}".format(repo, pr)]))
        except (subprocess.CalledProcessError, ValueError):
            return None
        head = data.get("head") if isinstance(data, dict) else None
        sha = head.get("sha") if isinstance(head, dict) else None
        # Anything but a full sha is unreadable, never a "moved" head, which
        # would be skipped without failing the run.
        return sha if isinstance(sha, str) and _HEAD_RE.match(sha) else None

    def read_statuses(sha):
        data = json.loads(gh(["api", "repos/{0}/commits/{1}/statuses?per_page=100".format(repo, sha)]))
        if not isinstance(data, list) or not all(isinstance(s, dict) for s in data):
            raise ValueError("the statuses response is not a list of statuses")
        return data

    def post_status(sha, state, description):
        gh(["api", "-X", "POST", "repos/{0}/statuses/{1}".format(repo, sha), "-f", "state=" + state,
            "-f", "context=" + STATUS_CONTEXT, "-f", "description=" + description])

    crash = None
    try:
        run_post(entries, args.app_slug, read_head, read_statuses, post_status, results=report["results"])
    except Exception as exc:  # noqa: BLE001 -- the report must exist for the upload; the run still fails
        crash = "the poster stopped at an unexpected error ({0}: {1}); entries after it were not acted on".format(
            type(exc).__name__, exc)
        print("::error::merge-evidence-post: {0}".format(crash))
        traceback.print_exc()
    # The row a crash stopped at is the crash line itself, counted once.
    report["problems"] += ["#{0}: {1}".format(r["pr"], r["detail"]) for r in report["results"]
                           if r["action"] == "problem" and not (crash and r["detail"] == STOPPED_HERE)]
    if crash:
        report["crashed"] = True
        report["problems"].append(crash)
    write_report(report, args.report)
    if report["problems"]:
        print("merge-evidence-post: {0} problem(s); the run fails (the job summary and the {1} artifact "
              "list them)".format(len(report["problems"]), REPORT_ARTIFACT))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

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

    python3 -I wc_merge_evidence_post.py --plan post-plan.json --repo O/R --app-slug SLUG
"""
import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_merge_evidence import POST_PLAN_OUTCOMES, STATUS_CONTEXT  # noqa: E402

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


def run_post(entries, slug, read_head, read_statuses, post_status, log=print):
    """Act on each entry whose head is still current. The three reads/writes
    are passed in, so a test never reaches GitHub. Returns the posted list."""
    posted = []
    for entry in entries:
        pr, head = entry["pr"], entry["head"]
        current = read_head(pr)
        if current != head:
            log("merge-evidence-post: #{0}: head is {1}, the plan named {2}; skipped".format(
                pr, (current or "unreadable")[:12], head[:12]))
            continue
        try:
            statuses = read_statuses(head)
        except (subprocess.CalledProcessError, ValueError) as exc:
            log("merge-evidence-post: #{0}: could not read the head's statuses ({1}); skipped".format(pr, exc))
            continue
        state = action_for(prior_state(statuses, slug), entry["outcome"])
        if state is None:
            continue
        if state not in STATES:
            raise ValueError("refusing to post state {0!r}".format(state))
        post_status(head, state, describe(state, entry["first_unmet"]))
        posted.append({"pr": pr, "head": head, "state": state})
        log("merge-evidence-post: #{0}: posted {1} on {2}".format(pr, state, head[:12]))
    return posted


def _gh(args):
    return subprocess.run(["gh"] + args, capture_output=True, text=True, check=True).stdout


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--plan", required=True)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY"))
    parser.add_argument("--app-slug", required=True)
    args = parser.parse_args(argv)
    try:
        with open(args.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        print("::error::merge-evidence-post: the plan is unreadable ({0}); nothing is posted".format(exc))
        return 1
    entries, problems = validate_plan(plan)
    for line in problems:
        print("merge-evidence-post: skipped: {0}".format(line))
    repo = args.repo

    def read_head(pr):
        try:
            return (json.loads(_gh(["api", "repos/{0}/pulls/{1}".format(repo, pr)])).get("head") or {}).get("sha")
        except (subprocess.CalledProcessError, ValueError):
            return None

    def read_statuses(sha):
        return json.loads(_gh(["api", "repos/{0}/commits/{1}/statuses?per_page=100".format(repo, sha)]))

    def post_status(sha, state, description):
        _gh(["api", "-X", "POST", "repos/{0}/statuses/{1}".format(repo, sha), "-f", "state=" + state,
             "-f", "context=" + STATUS_CONTEXT, "-f", "description=" + description])

    run_post(entries, args.app_slug, read_head, read_statuses, post_status)
    return 0


if __name__ == "__main__":
    sys.exit(main())

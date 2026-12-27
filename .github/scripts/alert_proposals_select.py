#!/usr/bin/env python3
"""The `select` job's entry point (spec 150, FR-007, FR-012a).

Reads `classes.json` (from `read`) and the previous settled-class record
($PREVIOUS_RECORD, fetched by the `fetch` mode, whose status arrives as
$PREVIOUS_FETCH: `none` when no run has ever recorded one, `expired` when the
last one aged out (both start from an empty record); anything but `found`,
`none` or `expired` selects nothing, T-MF151), finds open and owner-closed alert-proposal
draft PRs, and writes `selection.json` into $HANDOFF_DIR: the selected
classes (at most CAP), skipped counts and the updated record. Stdlib only;
GitHub I/O is `Api.proposal_prs`. No alert number in any value.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_class  # noqa: E402
import alert_proposal  # noqa: E402
from wc_decided_alert_register import emit  # noqa: E402

MARKER_RE = re.compile(
    r"<!-- alert-class: ([0-9a-f]{16}) fingerprint: ([0-9a-f]{16}) -->")


LABEL = "alert-proposal"
LIST_TIMEOUT = 300  # every page of the listing, under the job's 15 minutes


class Api:
    def __init__(self, repo, run=subprocess.run):
        self.repo, self._run = repo, run

    def proposal_prs(self):
        """[{state, merged, body}] of every alert-proposal PR. The listing
        follows every page (T-MF45): a fixed `--limit` cut it short past
        its size, and an unseen open or owner-closed draft would be
        proposed again. The pulls endpoint needs only `pull-requests:
        read`; the label is filtered here. Any failure fails the run."""
        proc = self._run(
            ["gh", "api", "--paginate", "--slurp",
             "repos/{0}/pulls?state=all&per_page=100".format(self.repo)],
            capture_output=True, text=True, check=False,
            timeout=LIST_TIMEOUT)
        if proc.returncode != 0:
            raise RuntimeError("pr listing failed")
        pages = json.loads(proc.stdout)
        if not isinstance(pages, list) or not all(
                isinstance(page, list) for page in pages):
            raise ValueError("pr listing is not a list of pages")
        out = []
        for p in (p for page in pages for p in page):
            if not isinstance(p, dict):
                raise ValueError("pr listing holds a non-object")
            labels = {(lb or {}).get("name") for lb in p.get("labels") or []
                      if isinstance(lb, dict)}
            if LABEL not in labels:
                continue
            out.append({"state": str(p.get("state") or "").upper(),
                        "merged": bool(p.get("merged_at")),
                        "body": p.get("body") or ""})
        return out


def split_prs(prs):
    """(open (class_key, fingerprint) set, settled (class_key, fingerprint)
    list). An open draft carries its fingerprint so `select` matches it on
    both (T-MF84). A draft the owner closed OR merged is settled under its
    fingerprint (T-MF99): a merged draft dropped from both sets let the
    class be selected again and its merged branch pushed over."""
    opened, closed = set(), []
    for p in prs:
        m = MARKER_RE.search(p["body"])
        if not m:
            continue
        if p["state"] == "OPEN" and not p["merged"]:
            opened.add((m.group(1), m.group(2)))
        elif p["state"] in ("CLOSED", "MERGED") or p["merged"]:
            closed.append((m.group(1), m.group(2)))
    return opened, closed


def load_record(path, dropped=None):
    """(record, ok). The previous run's record; a malformed entry is dropped
    and named in `dropped` (T-MF120). No file (the first run) is an empty
    record and ok. A file that cannot be read, is not valid JSON or whose
    top level is not a record gives ok False and a note in `dropped`
    (T-MF129): it is never read as an empty record, which would select
    every settled class again."""
    dropped = [] if dropped is None else dropped
    if not path or not os.path.exists(path):
        return alert_class.empty_record(), True
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        dropped.append("the previous record cannot be read ({0})".format(
            type(exc).__name__))
        return alert_class.empty_record(), False
    except ValueError:
        dropped.append("the previous record is not valid JSON")
        return alert_class.empty_record(), False
    record = alert_class.read_record(data, dropped)
    return record, alert_class.RECORD_UNREADABLE not in dropped


RECORD_ARTIFACT = "alert-settled-classes"
WORKFLOW_FILE = "propose-alert-resolutions.yml"
FETCH_RUNS = 20  # completed runs listed per page, newest first
FETCH_PAGES = 250  # pages walked back before the walk itself fails closed
FOUND, NONE, FAILED = "found", "none", "failed"
EXPIRED = "expired"  # newest record aged out: start empty, say so


def _run_pages(gh, repo):
    """Yield each page of completed run ids, newest first, or None once
    when a page cannot be read. The last page is the one shorter than
    FETCH_RUNS (T-MF159: the walk pages back past the newest FETCH_RUNS
    runs instead of stopping at them)."""
    for page in range(1, FETCH_PAGES + 1):
        out = gh(["api", "repos/{0}/actions/workflows/{1}/runs?status="
                  "completed&per_page={2}&page={3}".format(
                      repo, WORKFLOW_FILE, FETCH_RUNS, page)])
        try:
            ids = [r["id"] for r in json.loads(out)["workflow_runs"]]
        except (TypeError, ValueError, KeyError):
            yield None
            return
        if not all(type(i) is int for i in ids):
            yield None
            return
        yield ids
        if len(ids) < FETCH_RUNS:
            return
    yield None  # FETCH_PAGES full pages and still more: never NONE


def fetch_previous(repo, dest, run=subprocess.run):
    """FOUND, NONE or FAILED (T-MF151, T-MF159): walk the completed runs,
    newest first and page by page, for the newest `alert-settled-classes`
    artifact and download it into `dest`. A run that holds no such
    artifact (a failed or cancelled run) is passed over, however many of
    them there are. NONE only when every completed run there is was looked
    at and none held one -- no run ever recorded, a first rollout. The newest
    record having expired is EXPIRED: select starts empty and says so, since
    failing closed would skip the record job and never upload a new one. A
    failed listing, artifact read or download, or a walk cut short at
    FETCH_PAGES pages is FAILED, never NONE."""
    def gh(args):
        try:
            proc = run(["gh", *args], capture_output=True, text=True,
                       check=False, timeout=LIST_TIMEOUT)
        except (subprocess.SubprocessError, OSError):
            return None
        return proc.stdout if proc.returncode == 0 else None
    for ids in _run_pages(gh, repo):
        if ids is None:
            return FAILED
        status = _fetch_from(gh, repo, dest, ids)
        if status is not None:
            return status
    return NONE


def _fetch_from(gh, repo, dest, ids):
    """FOUND or FAILED from the first run in `ids` holding the record, or
    None when none of them holds one."""
    for run_id in ids:
        out = gh(["api", "repos/{0}/actions/runs/{1}/artifacts?name={2}"
                  .format(repo, run_id, RECORD_ARTIFACT)])
        try:
            arts = [a for a in json.loads(out)["artifacts"]
                    if a.get("name") == RECORD_ARTIFACT]
        except (TypeError, ValueError, KeyError, AttributeError):
            return FAILED
        if not arts:
            continue
        if any(a.get("expired") is True for a in arts):
            return EXPIRED  # older records have aged out too
        if any(a.get("expired") is not False for a in arts):
            return FAILED
        if gh(["run", "download", str(run_id), "--repo", repo, "--name",
               RECORD_ARTIFACT, "--dir", dest]) is None:
            return FAILED
        return FOUND if os.path.isfile(
            os.path.join(dest, "settled-classes.json")) else FAILED
    return None


def main_fetch(env, run=subprocess.run):
    """The fetch step: writes `status=<found|none|failed>` to
    $GITHUB_OUTPUT. Exits 0 on a failed fetch too: select reads the status
    and selects nothing, saying why."""
    dest = env.get("PREVIOUS_DIR", "")
    status = FAILED
    if dest:
        os.makedirs(dest, exist_ok=True)
        status = fetch_previous(env.get("GITHUB_REPOSITORY", ""), dest, run)
    path = env.get("GITHUB_OUTPUT", "")
    if not path:
        emit("**FAILED**: GITHUB_OUTPUT is empty\n", env)
        return 1
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("status={0}\n".format(status))
    return 0


def fail_closed(out_dir, why, env):
    """Select nothing, say why, and fail the step, so no agent, publish or
    record job runs and no empty record replaces the last good one."""
    alert_proposal.write_handoff(
        os.path.join(out_dir, "selection.json"),
        {"selected": [], "skipped": {"cap": 0, "settled": 0,
                                     "open_proposal": 0},
         "record": alert_class.empty_record()})
    emit(alert_proposal.assert_no_alert_numbers(
        "## Alert proposals: select\n\n**FAILED**: {0}; nothing is "
        "selected this run\n".format(why)), env)
    return 1


def main(argv=None, env=None, api=None):
    env = os.environ if env is None else env
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "fetch":
        return main_fetch(env)
    out_dir = env.get("HANDOFF_DIR", "")
    if not out_dir:
        emit("**FAILED**: HANDOFF_DIR is empty\n", env)
        return 1
    try:
        classes = alert_proposal.read_handoff(
            os.path.join(out_dir, "classes.json"), ["classes"])["classes"]
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    api = api or Api(env.get("GITHUB_REPOSITORY", ""))
    try:
        opened, closed = split_prs(api.proposal_prs())
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        emit("**FAILED**: proposal PR listing failed\n",
             env)
        return 1
    # T-MF151: "no previous run" is the fetch step's `none`; anything but
    # `found` or `none` (a failed fetch, or no status at all) selects
    # nothing, so a settled class is never selected again for want of it.
    fetched = env.get("PREVIOUS_FETCH", "")
    previous = env.get("PREVIOUS_RECORD", "")
    if fetched not in (FOUND, NONE, EXPIRED):
        return fail_closed(out_dir, "the previous settled-class record "
                           "could not be fetched (status: {0})".format(
                               fetched or "unset"), env)
    if fetched == FOUND and not (previous and os.path.exists(previous)):
        return fail_closed(out_dir, "the fetched settled-class record is "
                           "missing", env)
    if fetched in (NONE, EXPIRED):
        previous = ""  # a first run: whatever is at the path is not ours
    dropped = []
    record, ok = load_record(previous, dropped)
    if not ok:
        # T-MF129: fail closed. An unreadable record selects nothing, and
        # the step fails, so no agent, publish or record job runs and no
        # empty record replaces the damaged one as the newest artifact.
        return fail_closed(out_dir, "the previous settled-class record is "
                           "unreadable ({0})".format("; ".join(dropped)), env)
    if classes:
        # No classes (kill switch, or nothing open) must not wipe the record.
        record = alert_class.prune(record, classes)
    selected, skipped, record = alert_class.select(
        classes, record, opened, closed)
    alert_proposal.write_handoff(os.path.join(out_dir, "selection.json"), {
        "selected": selected, "skipped": skipped, "record": record})
    emit("## Alert proposals: select\n\n- selected: {0}\n- skipped (cap): {1}"
         "\n- skipped (settled): {2}\n- skipped (open proposal): {3}\n".format(
             len(selected), skipped["cap"], skipped["settled"],
             skipped["open_proposal"]), env)
    if fetched == NONE:
        # T-MF159: say so when no run has ever recorded settled classes.
        emit("- previous settled-class record: none (no run has recorded "
             "one yet); starting from an empty record\n", env)
    if fetched == EXPIRED:
        emit("- previous settled-class record: expired; starting from an "
             "empty record\n", env)
    if dropped:
        emit(alert_proposal.assert_no_alert_numbers(
            "- settled-class record entries dropped: {0} ({1})\n".format(
                len(dropped), "; ".join(dropped))), env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

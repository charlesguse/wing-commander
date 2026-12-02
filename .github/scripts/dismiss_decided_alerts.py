#!/usr/bin/env python3
"""Dismiss code-scanning alerts of owner-decided classes (spec 138).

Reads the register `.github/decided-alert-classes.json`. For every entry
whose rule has open alerts, runs the entry's precondition (argv, no shell,
no GitHub token in its environment); only a passing precondition lets the
alerts of that rule be dismissed with the entry's reason and note. Stdlib only. All GitHub I/O goes through the
`Api` class so tests replace it. The dismissal is the only write. After
dismissing, the script reads each affected pull request's code-scanning
check and reports its state in the summary; it re-runs nothing.

Exit 0: ok, paused, or empty register. Exit 1: any failure (see the
`failed` flag in `process`). Contract: specs/138-auto-dismiss-decided-alerts/
contracts/register-and-script.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# The register path has one home (CLAUDE.md "Shared logic has exactly one
# home"; Gate 112 refuses a second copy of it).
from wc_decided_alert_register import REGISTER_PATH  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTER = REPO_ROOT / REGISTER_PATH
PRECONDITION_TIMEOUT = 600
# The whole run's precondition and GitHub time stays under the job's
# 20-minute timeout (verify-dismiss-decided-alerts.py holds the two
# together), so a hanging precondition ends as unevaluable, a hanging `gh`
# call as a failed one, and the summary is still written.
RUN_BUDGET = 15 * 60
GH_TIMEOUT = 120
REASONS = ("false positive", "won't fix", "used in tests")
NOTE_MAX = 280
ID_RE = re.compile(r"^[a-z0-9-]+$")
# The pull request's checks list shows the code-scanning check under the
# heading "Code scanning results"; its check runs are named after the tool
# ("CodeQL") and belong to this app.
CHECK_NAME = "Code scanning results"
CHECK_APP = "github-advanced-security"
PR_REF_RE = re.compile(r"^refs/pull/(\d+)/merge$")
# Preconditions are offline gates: their environment carries no GitHub
# token (owner decision, 2026-12-02). These are the variables `gh` reads a
# token from; the step sets GH_TOKEN. The script's own `gh` calls keep it.
# verify-dismiss-decided-alerts.py holds every token-carrying variable of
# the workflow step to this list.
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN",
              "GITHUB_ENTERPRISE_TOKEN")


class RegisterError(Exception):
    """The register cannot be read or is not a JSON array."""


class ListingError(Exception):
    """The alert listing failed or was partial."""


class ReadError(Exception):
    """Re-reading a single alert failed (as opposed to it not being open)."""


def load_register(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RegisterError(f"register unreadable: {exc}") from exc
    if not isinstance(data, list):
        raise RegisterError("register is not a JSON array")
    return data


def _entry_problems(entry):
    if not isinstance(entry, dict):
        return ["entry is not an object"]
    out = []
    for key, typ in (("id", str), ("rule_id", str), ("reason", str),
                     ("note", str), ("precondition", list)):
        if not isinstance(entry.get(key), typ):
            out.append(f"field `{key}` missing or not a {typ.__name__}")
    if out:
        return out
    if not ID_RE.fullmatch(entry["id"]):
        out.append("`id` must match [a-z0-9-]+")
    if not entry["rule_id"]:
        out.append("`rule_id` is empty")
    pre = entry["precondition"]
    if not pre or not all(isinstance(a, str) and a for a in pre):
        out.append("`precondition` must be a non-empty list of strings")
    if entry["reason"] not in REASONS:
        out.append("`reason` is outside the allowed set")
    if entry["id"] and entry["id"] not in entry["note"]:
        out.append("`note` does not contain `id`")
    if len(entry["note"]) > NOTE_MAX:
        out.append(f"`note` is longer than {NOTE_MAX} characters")
    return out


def validate_register(data):
    """Return (valid_entries, problems). problems: list of dicts with
    `rule_id` (str or None), `entry` (id or index label) and `message`."""
    problems = []
    bad = set()
    for i, entry in enumerate(data):
        msgs = _entry_problems(entry)
        for m in msgs:
            problems.append(_problem(i, entry, m))
        if msgs:
            bad.add(i)
    for field in ("id", "rule_id"):
        seen = {}
        for i, entry in enumerate(data):
            if isinstance(entry, dict) and isinstance(entry.get(field), str):
                seen.setdefault(entry[field], []).append(i)
        for value, idxs in seen.items():
            if len(idxs) > 1:
                for i in idxs:
                    bad.add(i)
                    problems.append(_problem(
                        i, data[i], f"duplicate `{field}` {value!r}"))
    valid = [e for i, e in enumerate(data) if i not in bad]
    return valid, problems


def _problem(i, entry, message):
    rule = entry.get("rule_id") if isinstance(entry, dict) else None
    ident = entry.get("id") if isinstance(entry, dict) else None
    return {
        "rule_id": rule if isinstance(rule, str) and rule else None,
        "entry": ident if isinstance(ident, str) and ident else f"#{i}",
        "message": message,
    }


class Api:
    """The only place that talks to GitHub (through `gh`)."""

    def __init__(self, repo, alerts_json=None, deadline=None):
        self.repo = repo
        self.alerts_json = alerts_json
        self._fixture = None
        # time.monotonic() after which no `gh` call starts (RUN_BUDGET)
        self.deadline = deadline

    def _gh(self, args):
        limit = GH_TIMEOUT
        if self.deadline is not None:
            limit = min(limit, self.deadline - time.monotonic())
            if limit <= 0:
                return 1, "", "not called: the run's time budget is spent"
        try:
            proc = subprocess.run(["gh", *args], capture_output=True,
                                  text=True, check=False, timeout=limit)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, "", str(exc)
        return proc.returncode, proc.stdout, proc.stderr

    def _pages(self, path, empty_on_404=False):
        rc, out, err = self._gh(["api", "--paginate", "--slurp", path])
        if rc != 0 and empty_on_404 and "404" in err:
            return []  # e.g. a pull request with no analysis yet
        if rc != 0:
            raise ListingError(f"gh api failed: {err.strip()[:300]}")
        try:
            return [x for page in json.loads(out) for x in page]
        except (ValueError, TypeError) as exc:
            raise ListingError(f"listing not parseable: {exc}")

    def list_alerts(self):
        if self.alerts_json:
            try:
                self._fixture = json.loads(
                    Path(self.alerts_json).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ListingError(f"alerts fixture unreadable: {exc}")
            return self._fixture
        base = f"repos/{self.repo}/code-scanning/alerts?per_page=100"
        alerts = {a["number"]: a for a in self._pages(base)}
        # The default listing covers the default branch only; an alert that
        # exists only on a pull request's merge ref needs its own listing.
        prs = self._pages(f"repos/{self.repo}/pulls?state=open&per_page=100")
        for pr in prs:
            ref = f"refs/pull/{pr['number']}/merge"
            for a in self._pages(f"{base}&ref={ref}", empty_on_404=True):
                kept = alerts.setdefault(a["number"], a)
                kept.setdefault("_pr_refs", []).append(ref)
        return list(alerts.values())

    def get_alert(self, number):
        if self._fixture is not None:
            for a in self._fixture:
                if a.get("number") == number:
                    return a
            return None
        rc, out, _ = self._gh(
            ["api", f"repos/{self.repo}/code-scanning/alerts/{number}"])
        if rc != 0:
            raise ReadError(f"alert {number} unreadable")
        try:
            return json.loads(out)
        except ValueError as exc:
            raise ReadError(f"alert {number} not parseable") from exc

    def dismiss(self, number, reason, note):
        """The only alert write. Return (ok, detail)."""
        rc, _, err = self._gh([
            "api", "-X", "PATCH",
            f"repos/{self.repo}/code-scanning/alerts/{number}",
            "-f", "state=dismissed", "-f", f"dismissed_reason={reason}",
            "-f", f"dismissed_comment={note}"])
        return rc == 0, err.strip()[:200]

    def pr_check_conclusion(self, pr):
        """Return the state of the PR head's code-scanning check runs (see
        check_state), or None when it cannot be read. Read-only."""
        rc, out, _ = self._gh(["api", f"repos/{self.repo}/pulls/{pr}",
                               "--jq", ".head.sha"])
        sha = out.strip()
        if rc != 0 or not sha:
            return None
        rc, out, _ = self._gh([
            "api", "--paginate", "--slurp",
            f"repos/{self.repo}/commits/{sha}/check-runs"
            "?per_page=100&filter=latest"])
        if rc != 0:
            return None
        try:
            runs = [r for page in json.loads(out)
                    for r in (page.get("check_runs") or [])]
        except (ValueError, TypeError, AttributeError):
            return None
        return check_state(runs)


def check_state(runs):
    """The code-scanning state from a head's check runs: those of CHECK_APP.
    "failure" when any failed, "in progress" while one has no conclusion,
    else their conclusion(s); None when there is none."""
    mine = [r.get("conclusion") for r in runs if isinstance(r, dict)
            and (r.get("app") or {}).get("slug") == CHECK_APP]
    if not mine:
        return None
    if "failure" in mine:
        return "failure"
    if None in mine:
        return "in progress"
    return ", ".join(sorted(set(mine)))


def precondition_env(base=None):
    """The environment a precondition runs with: this process's, without
    any TOKEN_VARS. A precondition that needs the token does not find it
    there, so it fails or is unevaluable and the run fails. This keeps the
    token out of a precondition's way, not out of its reach: the child runs
    as the same user as this process, whose environment still holds it."""
    base = os.environ if base is None else base
    return {k: v for k, v in base.items() if k not in TOKEN_VARS}


def run_precondition(argv, timeout=PRECONDITION_TIMEOUT):
    """Return 'pass', 'fail' (exit 1) or 'unevaluable' (cannot run, timed
    out, crashed or any other non-zero status). Never raises."""
    try:
        # Output goes to DEVNULL and the child leads its own process group,
        # so a timeout kills grandchildren too and no pipe can keep us waiting.
        proc = subprocess.Popen(argv, cwd=REPO_ROOT, shell=False,
                                env=precondition_env(),
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                start_new_session=True)
    except (OSError, ValueError):
        return "unevaluable"
    # Wait for the leader to exit WITHOUT reaping it (WNOWAIT), so its pid
    # cannot be reused before the group kill below.
    deadline = time.monotonic() + timeout
    timed_out = lost = False
    while True:
        try:
            done = os.waitid(os.P_PID, proc.pid,
                             os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            # Reaped elsewhere (e.g. SIGCHLD ignored): its exit status is
            # gone, and Popen would report it as 0.
            done = lost = True
        if done:
            break
        if time.monotonic() >= deadline:
            timed_out = True
            break
        time.sleep(0.05)
    if lost:
        # The leader is gone and its pid may already be another process's,
        # so no group kill: it could hit an unrelated process group.
        proc.returncode = -1  # nothing left for Popen to wait on
        return "unevaluable"
    try:  # also reaps grandchildren a normally-exiting precondition left
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    code = proc.wait()
    if timed_out:
        return "unevaluable"
    if code == 0:
        return "pass"
    if code == 1:
        return "fail"
    return "unevaluable"


def _parse_ts(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def possibly_reopened(alert):
    if alert.get("dismissed_at"):
        return False
    created, updated = _parse_ts(alert.get("created_at")), _parse_ts(
        alert.get("updated_at"))
    if created is None or updated is None:
        return True  # cannot tell: leave it open
    return updated > created


def _is_open(alert):
    return alert.get("state") == "open"


def _rule(alert):
    rule = alert.get("rule")
    return rule.get("id") if isinstance(rule, dict) else None


def check_report_step(api, dismissed, notes):
    """After dismissals, read each affected PR's code-scanning check and
    report its state in the summary. Report only: it never re-runs or
    writes anything, and never changes the run's outcome."""
    prs = set()
    for alert in dismissed:
        refs = [(alert.get("most_recent_instance") or {}).get("ref") or ""]
        refs += alert.get("_pr_refs") or []
        for ref in refs:
            m = PR_REF_RE.match(ref)
            if m:
                prs.add(int(m.group(1)))
    for pr in sorted(prs):
        conclusion = api.pr_check_conclusion(pr)
        if conclusion == "failure":
            notes.append(f"PR #{pr}: `{CHECK_NAME}` check was failing "
                         "when read at the time of the run, which may be "
                         "before GitHub recomputed it (reported only)")
        else:
            notes.append(f"PR #{pr}: `{CHECK_NAME}` check is "
                         f"{conclusion or 'not readable'}")


def process(entries, problems, alerts, api, dry_run, timeout,
            deadline=None):
    """Return the run result dict (no I/O besides api and preconditions).
    `deadline` (time.monotonic()) bounds all precondition time together."""
    result = {"rules": [], "problems": problems, "unregistered": 0,
              "failed": bool(problems), "check_notes": []}
    registered = {e["rule_id"] for e in entries}
    malformed_rules = {p["rule_id"] for p in problems if p["rule_id"]}
    dismissed_alerts = []
    for alert in alerts:
        rule = _rule(alert)
        if _is_open(alert) and rule not in registered \
                and rule not in malformed_rules:
            result["unregistered"] += 1
    for rule in sorted(malformed_rules):
        opened = [a for a in alerts if _rule(a) == rule and _is_open(a)]
        if opened:
            result["rules"].append({
                "entry": ", ".join(sorted(
                    {p["entry"] for p in problems if p["rule_id"] == rule})),
                "rule_id": rule, "precondition": "not run",
                "alerts": [(a["number"], "left-open:malformed-entry")
                           for a in opened]})
    for entry in entries:
        mine = [a for a in alerts if _rule(a) == entry["rule_id"]]
        opened = [a for a in mine if _is_open(a)]
        if not opened:
            continue
        left = timeout if deadline is None else min(
            timeout, deadline - time.monotonic())
        if left <= 0:
            outcome = "unevaluable (not run: the run's time budget is spent)"
        else:
            outcome = run_precondition(entry["precondition"], left)
        row = {"entry": entry["id"], "rule_id": entry["rule_id"],
               "precondition": outcome, "alerts": []}
        result["rules"].append(row)
        for alert in opened:
            n = alert["number"]
            if outcome == "fail":
                row["alerts"].append((n, "left-open:precondition-failed"))
                result["failed"] = True
            elif outcome != "pass":
                row["alerts"].append((n, "left-open:precondition-unevaluable"))
                result["failed"] = True
            elif possibly_reopened(alert):
                row["alerts"].append((n, "left-open:possibly-reopened"))
            else:
                try:
                    fresh = alert if dry_run else api.get_alert(n)
                except ReadError:
                    row["alerts"].append((n, "left-open:reread-failed"))
                    result["failed"] = True
                    continue
                if fresh is None or not _is_open(fresh):
                    row["alerts"].append((n, "untouched:not-open"))
                elif possibly_reopened(fresh):
                    # reopened between the listing and this re-read
                    row["alerts"].append((n, "left-open:possibly-reopened"))
                elif dry_run:
                    row["alerts"].append((n, "dismissed (dry-run)"))
                else:
                    ok, detail = api.dismiss(n, entry["reason"], entry["note"])
                    if ok:
                        row["alerts"].append((n, "dismissed"))
                        dismissed_alerts.append(alert)
                    else:
                        row["alerts"].append(
                            (n, f"left-open:dismissal-refused ({detail})"))
                        result["failed"] = True
        row["not_open"] = sum(1 for a in mine if not _is_open(a))
    if dismissed_alerts:
        check_report_step(api, dismissed_alerts, result["check_notes"])
    return result


def render(result, paused=False, error=None):
    lines = ["## Decided alert classes", ""]
    if paused:
        lines.append("paused: `WING_COMMANDER_DECIDED_ALERTS_PAUSED` is set; "
                     "nothing dismissed.")
        return "\n".join(lines) + "\n"
    if error:
        lines.append(f"**FAILED**: {error}")
        return "\n".join(lines) + "\n"
    for p in result["problems"]:
        lines.append(f"- **malformed entry** `{p['entry']}`"
                     f"{' (rule `' + p['rule_id'] + '`)' if p['rule_id'] else ''}"
                     f": {p['message']}")
    if not result["rules"] and not result["problems"]:
        lines.append("Nothing to dismiss: the register is empty or no "
                     "registered rule has an open alert.")
    for row in result["rules"]:
        lines.append(f"### `{row['entry']}` rule `{row['rule_id']}`: "
                     f"precondition {row['precondition']}")
        for n, disp in row["alerts"]:
            lines.append(f"- alert #{n}: {disp}")
        if row.get("not_open"):
            lines.append(f"- {row['not_open']} non-open alert(s) of this "
                         "rule: untouched:not-open")
        if any(d == "left-open:possibly-reopened" for _, d in row["alerts"]):
            lines.append("- note: `updated_at` may also move on a new "
                         "analysis instance, so a possibly-reopened alert "
                         "may be a fresh one; its PR check can stay red "
                         "(spec 138 R6)")
    for note in result["check_notes"]:
        lines.append(f"- {note}")
    lines.append("")
    lines.append(f"Unregistered open alerts left untouched: "
                 f"{result['unregistered']}")
    lines.append(f"Outcome: {'failed' if result['failed'] else 'ok'}")
    return "\n".join(lines) + "\n"


def emit(text, env):
    sys.stdout.write(text)
    path = env.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(text)


def main(argv=None, env=None, api=None, timeout=PRECONDITION_TIMEOUT):
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", default=str(DEFAULT_REGISTER))
    ap.add_argument("--alerts-json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    deadline = time.monotonic() + RUN_BUDGET

    # The workflow hands over GitHub's `vars.X == 'true'` (docs/reference.md
    # switch rule), so only the exact string "true" pauses.
    if env.get("DECIDED_ALERTS_PAUSED", "") == "true":
        emit(render(None, paused=True), env)
        return 0
    try:
        data = load_register(args.register)
    except RegisterError as exc:
        emit(render(None, error=str(exc)), env)
        return 1
    entries, problems = validate_register(data)
    if not data:
        emit(render({"rules": [], "problems": [], "unregistered": 0,
                     "failed": False, "check_notes": []}), env)
        return 0
    repo = env.get("GITHUB_REPOSITORY", "")
    if api is None and not repo and not args.alerts_json:
        emit(render(None, error="GITHUB_REPOSITORY is empty"), env)
        return 1
    api = api or Api(repo, args.alerts_json, deadline)
    try:
        alerts = api.list_alerts()
    except ListingError as exc:
        emit(render(None, error=f"alert listing failed: {exc}"), env)
        return 1
    result = process(entries, problems, alerts, api, args.dry_run, timeout,
                     deadline)
    emit(render(result), env)
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

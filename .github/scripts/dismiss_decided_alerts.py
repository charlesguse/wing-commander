#!/usr/bin/env python3
"""Dismiss code-scanning alerts of owner-decided classes (spec 138).

Reads the register `.github/decided-alert-classes.json`. For every entry
whose rule has open alerts, runs the entry's precondition (argv, no shell);
only a passing precondition lets the alerts of that rule be dismissed with
the entry's reason and note. Stdlib only. All Alert I/O goes through the
`Api` class so tests replace it.

Exit 0: ok, paused, or empty register. Exit 1: any failure (see
`overall_failed`). Contract: specs/138-auto-dismiss-decided-alerts/
contracts/register-and-script.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTER = REPO_ROOT / ".github" / "decided-alert-classes.json"
PRECONDITION_TIMEOUT = 600
REASONS = ("false positive", "won't fix", "used in tests")
NOTE_MAX = 280
ID_RE = re.compile(r"^[a-z0-9-]+$")
CHECK_NAME = "Code scanning results"
ANALYSIS_WORKFLOW = "CodeQL"
PR_REF_RE = re.compile(r"^refs/pull/(\d+)/merge$")


class RegisterError(Exception):
    """The register cannot be read or is not a JSON array."""


class ListingError(Exception):
    """The alert listing failed or was partial."""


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
    if not ID_RE.match(entry["id"]):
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

    def __init__(self, repo, alerts_json=None):
        self.repo = repo
        self.alerts_json = alerts_json
        self._fixture = None

    def _gh(self, args):
        try:
            proc = subprocess.run(["gh", *args], capture_output=True,
                                  text=True, check=False)
        except OSError as exc:
            return 1, "", str(exc)
        return proc.returncode, proc.stdout, proc.stderr

    def list_alerts(self):
        if self.alerts_json:
            try:
                self._fixture = json.loads(
                    Path(self.alerts_json).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ListingError(f"alerts fixture unreadable: {exc}")
            return self._fixture
        rc, out, err = self._gh([
            "api", "--paginate", "--slurp",
            f"repos/{self.repo}/code-scanning/alerts?per_page=100"])
        if rc != 0:
            raise ListingError(f"gh api failed: {err.strip()[:300]}")
        try:
            pages = json.loads(out)
            alerts = [a for page in pages for a in page]
        except (ValueError, TypeError) as exc:
            raise ListingError(f"listing not parseable: {exc}")
        return alerts

    def get_alert(self, number):
        if self._fixture is not None:
            for a in self._fixture:
                if a.get("number") == number:
                    return a
            return None
        rc, out, _ = self._gh(
            ["api", f"repos/{self.repo}/code-scanning/alerts/{number}"])
        if rc != 0:
            return None
        try:
            return json.loads(out)
        except ValueError:
            return None

    def dismiss(self, number, reason, note):
        """The only alert write. Return (ok, detail)."""
        rc, _, err = self._gh([
            "api", "-X", "PATCH",
            f"repos/{self.repo}/code-scanning/alerts/{number}",
            "-f", "state=dismissed", "-f", f"dismissed_reason={reason}",
            "-f", f"dismissed_comment={note}"])
        return rc == 0, err.strip()[:200]

    def pr_check_state(self, pr):
        """Return (conclusion or None, analysis_run_id or None)."""
        rc, out, _ = self._gh(["api", f"repos/{self.repo}/pulls/{pr}",
                               "--jq", ".head.sha"])
        sha = out.strip()
        if rc != 0 or not sha:
            return None, None
        rc, out, _ = self._gh([
            "api", f"repos/{self.repo}/commits/{sha}/check-runs?per_page=100",
            "--jq", f'[.check_runs[] | select(.name == "{CHECK_NAME}")]'
                    " | .[0].conclusion"])
        conclusion = out.strip() if rc == 0 and out.strip() != "null" else None
        rc, out, _ = self._gh([
            "api", f"repos/{self.repo}/actions/runs?head_sha={sha}",
            "--jq", f'[.workflow_runs[] | select(.name == "{ANALYSIS_WORKFLOW}")]'
                    " | .[0].id"])
        run_id = out.strip() if rc == 0 and out.strip() not in ("", "null") else None
        return conclusion, run_id

    def rerun_failed(self, run_id):
        rc, _, _ = self._gh(["run", "rerun", str(run_id), "--failed",
                             "--repo", self.repo])
        return rc == 0


def run_precondition(argv, timeout=PRECONDITION_TIMEOUT):
    """Return 'pass', 'fail' (exit 1) or 'unevaluable' (cannot run, timed
    out, crashed or any other non-zero status). Never raises."""
    try:
        proc = subprocess.run(argv, cwd=REPO_ROOT, shell=False, check=False,
                              timeout=timeout, capture_output=True)
    except (OSError, subprocess.SubprocessError, ValueError):
        return "unevaluable"
    if proc.returncode == 0:
        return "pass"
    if proc.returncode == 1:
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


def rerun_enabled(env):
    return env.get("RERUN_ON_STALE_CHECK", "1").strip().lower() not in (
        "0", "false", "off", "no")


def stale_check_step(api, dismissed, env, notes):
    """FR-016: after dismissals, re-read the PR's code-scanning check and
    re-run the analysis when it is still red. Non-fatal; reports in notes."""
    prs = {}
    for alert in dismissed:
        ref = (alert.get("most_recent_instance") or {}).get("ref") or ""
        m = PR_REF_RE.match(ref)
        if m:
            prs.setdefault(int(m.group(1)), []).append(alert["number"])
    for pr in sorted(prs):
        conclusion, run_id = api.pr_check_state(pr)
        if conclusion != "failure":
            notes.append(f"PR #{pr}: `{CHECK_NAME}` check is "
                         f"{conclusion or 'not readable'}")
            continue
        if not rerun_enabled(env) or not run_id:
            notes.append(f"PR #{pr}: `{CHECK_NAME}` check still failing after "
                         "dismissal; no rerun done")
            continue
        ok = api.rerun_failed(run_id)
        notes.append(f"PR #{pr}: `{CHECK_NAME}` check still failing after "
                     f"dismissal; rerun of run {run_id} "
                     f"{'requested' if ok else 'FAILED to start'}")


def process(entries, problems, alerts, api, dry_run, timeout, env):
    """Return the run result dict (no I/O besides api and preconditions)."""
    result = {"rules": [], "problems": problems, "unregistered": 0,
              "failed": bool(problems), "stale_notes": []}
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
        outcome = run_precondition(entry["precondition"], timeout)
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
                fresh = alert if dry_run else api.get_alert(n)
                if fresh is None or not _is_open(fresh):
                    row["alerts"].append((n, "untouched:not-open"))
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
        for alert in mine:
            if not _is_open(alert):
                row["alerts"].append((alert["number"], "untouched:not-open"))
    if dismissed_alerts:
        stale_check_step(api, dismissed_alerts, env, result["stale_notes"])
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
    for note in result["stale_notes"]:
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
                     "failed": False, "stale_notes": []}), env)
        return 0
    api = api or Api(env.get("GITHUB_REPOSITORY", ""), args.alerts_json)
    try:
        alerts = api.list_alerts()
    except ListingError as exc:
        emit(render(None, error=f"alert listing failed: {exc}"), env)
        return 1
    result = process(entries, problems, alerts, api, args.dry_run, timeout,
                     env)
    emit(render(result), env)
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

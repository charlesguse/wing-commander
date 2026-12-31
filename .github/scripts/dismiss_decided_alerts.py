#!/usr/bin/env python3
"""The dismissal half of the decided-alert dismissal (spec 138).

Runs in dismiss-decided-alerts.yml's `dismiss` job, the only job that holds
`security-events: write` (owner decision, 2026-12-03). It runs no register
command: a precondition ran in the credential-free `preconditions` job,
and its verdict reaches this job only as the verdicts file that job
uploaded, read here strictly as data (wc_decided_alert_register
.read_verdicts: every key and type checked, nothing executed). Its only
process launch is the `gh` call in `Api._gh`
(verify-dismiss-decided-alerts.py holds both).

Reads the register `.github/decided-alert-classes.json` itself and
validates it through wc_decided_alert_register. An open alert of a rule is
dismissed, with its entry's reason and note, only when that entry is valid
in this job's own read of the register, the verdicts file was computed
from the same register (its sha256 matches) at the commit this job checked
out ($CHECKOUT_COMMIT, the checkout step's `commit` output) and records
`pass` for the rule. A missing, unreadable, malformed or mismatching verdicts file makes
every entry unevaluable: nothing is dismissed and the run fails. A
`fail` or `unevaluable` verdict fails the run whether or not its rule has
an open alert, so a precondition that stops passing shows on the first run
after (SC-004), not only once an alert of its rule appears. An
`unproven` verdict dismisses nothing and is reported as held for the
owner without failing the run (spec 150 T-MF106). Stdlib
only. All GitHub I/O goes through the `Api` class so tests replace it. The
dismissal is the only write. After dismissing, the script reads each
affected pull request's code-scanning check and reports its state in the
summary; it re-runs nothing.

Exit 0: ok, paused, or empty register with a valid verdicts file. Exit 1:
any failure (see the `failed` flag in `process`). Contract:
specs/138-auto-dismiss-decided-alerts/contracts/register-and-script.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_alert_location  # noqa: E402
# The register path, its format and the verdicts file have one home
# (CLAUDE.md "Shared logic has exactly one home"; Gate 112 refuses a second
# copy of the path).
from wc_decided_alert_register import (  # noqa: E402
    REGISTER_PATH, VERDICTS_FILE, RegisterError, VerdictsError, emit,
    is_paused, read_register, read_verdicts, validate_register)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTER = REPO_ROOT / REGISTER_PATH
# All of the run's `gh` calls stay under the `dismiss` job's timeout
# (verify-dismiss-decided-alerts.py holds the two together), so a hanging
# call ends as a failed one and the summary is still written.
DISMISS_BUDGET = 10 * 60
GH_TIMEOUT = 120
# The pull request's checks list shows the code-scanning check under the
# heading "Code scanning results"; its check runs are named after the tool
# ("CodeQL") and belong to this app.
CHECK_NAME = "Code scanning results"
CHECK_APP = "github-advanced-security"
PR_REF_RE = re.compile(r"^refs/pull/(\d+)/(?:head|merge)$")
# GitHub's default code-scanning setup, which this repository uses, analyses
# a pull request's `head` ref; a workflow of one's own analyses `merge`. A
# ref with no analysis answers 404 or an empty list, never an error, so
# reading only the wrong one finds nothing and still ends ok.
PR_REF_KINDS = ("head", "merge")


class ListingError(Exception):
    """The alert listing failed or was partial."""


class ReadError(Exception):
    """Re-reading a single alert failed (as opposed to it not being open)."""


class Api:
    """The only place that talks to GitHub (through `gh`)."""

    def __init__(self, repo, alerts_json=None, deadline=None):
        self.repo = repo
        self.alerts_json = alerts_json
        self._fixture = None
        # time.monotonic() after which no `gh` call starts (DISMISS_BUDGET)
        self.deadline = deadline

    def _gh(self, args):
        limit = GH_TIMEOUT
        if self.deadline is not None:
            limit = min(limit, self.deadline - time.monotonic())
            if limit <= 0:
                return 1, "", "not called: the run's time budget is spent"
        try:
            # `read_file` returns files at commits pull request authors
            # choose: a byte that is not UTF-8 is replaced, or one such file
            # would end the whole run in a traceback.
            proc = subprocess.run(["gh", *args], capture_output=True,
                                  text=True, encoding="utf-8",
                                  errors="replace", check=False,
                                  timeout=limit)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, "", str(exc)
        return proc.returncode, proc.stdout, proc.stderr

    def _pages(self, path, empty_on_404=False):
        rc, out, err = self._gh(["api", "--paginate", "--slurp", path])
        # gh's own status marker, never a bare "404": a timeout's message
        # quotes the path, and a pull request numbered 1404 is in it.
        if rc != 0 and empty_on_404 and "HTTP 404" in err:
            return []  # e.g. a pull request with no analysis yet
        if rc != 0:
            raise ListingError(f"gh api failed: {err.strip()[:300]}")
        try:
            return [x for page in json.loads(out) for x in page]
        except (ValueError, TypeError) as exc:
            raise ListingError(f"listing not parseable: {exc}")

    def list_alerts(self, pull_requests=True):
        """Every alert of the default branch and, unless `pull_requests` is
        false, of each open pull request. The alert proposals ask for the
        default branch only (alert_proposals_read.py)."""
        if self.alerts_json:
            try:
                self._fixture = json.loads(
                    Path(self.alerts_json).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise ListingError(f"alerts fixture unreadable: {exc}")
            return self._fixture
        base = f"repos/{self.repo}/code-scanning/alerts?per_page=100"
        alerts = {a["number"]: a for a in self._pages(base)}
        if not pull_requests:
            return list(alerts.values())
        # The default listing covers the default branch only; an alert that
        # exists only on a pull request's ref needs its own listing.
        prs = self._pages(f"repos/{self.repo}/pulls?state=open&per_page=100")
        for pr in prs:
            for kind in PR_REF_KINDS:
                ref = f"refs/pull/{pr['number']}/{kind}"
                for a in self._pages(f"{base}&ref={ref}", empty_on_404=True):
                    kept = alerts.setdefault(a["number"], a)
                    kept.setdefault("_pr_refs", []).append(ref)
        return list(alerts.values())

    def read_file(self, path, sha):
        """The file's text at the alert instance's commit, or None when it
        is absent there (a 404: the location then falls back to the file
        level). Any other failure raises ReadError (T-MF40): a timeout or a
        5xx is not an absent file, and must not let a file-level entry
        match. The path is percent-encoded (T-MF39). Read-only."""
        rc, out, err = self._gh([
            "api", "-H", "Accept: application/vnd.github.raw+json",
            "repos/{0}/contents/{1}?ref={2}".format(
                self.repo, quote(path, safe="/"), quote(sha, safe=""))])
        if rc == 0:
            return out
        # gh's own status marker, as in _pages
        if "HTTP 404" in err:
            return None
        raise ReadError(f"{path} unreadable at {sha}: {err.strip()[:300]}")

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
    """GitHub reports an open alert that is only on a pull request as "open"
    in that ref's listing, but with a null state when it is read by number
    (seen 2026-12-31); its instance then holds the state. A null state with
    a dismissal on record, or any other instance state, is not open."""
    if "state" in alert and alert["state"] is None:
        inst = alert.get("most_recent_instance") or {}
        return not alert.get("dismissed_at") and inst.get("state") == "open"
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


def entry_verdict(entry, verdicts, verdicts_error):
    """(verdict, detail) for a valid entry, from the verdicts file only.
    A rejected file or a missing record is unevaluable."""
    if verdicts_error:
        return "unevaluable", "verdicts file rejected"
    if entry["id"] not in verdicts:
        return "unevaluable", "no verdict for this entry"
    return verdicts[entry["id"]]


def resolved_location(alert, api, cache):
    """The alert's resolved {file, job, step} (wc_alert_location), read once
    per (path, commit). An alert with no instance location resolves to
    nothing (null file), so it matches no entry that has a location. A read
    that failed for any reason but absence raises ReadError (T-MF41)."""
    inst = alert.get("most_recent_instance") or {}
    loc = inst.get("location") or {}
    path, line, sha = loc.get("path"), loc.get("start_line"), inst.get(
        "commit_sha")
    key = (path, sha)
    if key not in cache:
        try:
            cache[key] = api.read_file(path, sha) if path and sha else None
        except ReadError as exc:
            cache[key] = exc
    if isinstance(cache[key], ReadError):
        raise cache[key]
    return wc_alert_location.resolve_alert(
        path, line, lambda _p, text=cache[key]: text)


def _in_location(location, alert, api, cache):
    """True when the alert sits inside `location`. The instance path is
    compared first (the resolved file is that path), so an alert in another
    file costs no read."""
    inst = alert.get("most_recent_instance") or {}
    path = (inst.get("location") or {}).get("path")
    if path != location.get("file"):
        return False
    return wc_alert_location.match(location,
                                   resolved_location(alert, api, cache))


def process(entries, problems, alerts, api, dry_run, verdicts,
            verdicts_error=None):
    """Return the run result dict (no I/O besides api). `verdicts` is
    read_verdicts()' result; `verdicts_error` says why the file was
    rejected (then every entry is unevaluable). No register command runs
    here: a precondition's outcome is only ever read from `verdicts`."""
    result = {"rules": [], "problems": problems, "unregistered": 0,
              "location_unmatched": 0,
              "failed": bool(problems) or bool(verdicts_error),
              "verdicts_error": verdicts_error, "check_notes": [],
              "held": []}
    cache = {}
    claimed = set()  # numbers of open alerts some valid entry matched
    registered = {e["rule_id"] for e in entries}
    malformed_rules = {p["rule_id"] for p in problems if p["rule_id"]}
    dismissed_alerts = []
    for alert in alerts:
        rule = _rule(alert)
        if _is_open(alert) and rule not in registered \
                and rule not in malformed_rules:
            result["unregistered"] += 1
    for entry in entries:
        mine = [a for a in alerts if _rule(a) == entry["rule_id"]]
        unreadable = []  # alerts whose file read failed other than a 404
        if entry.get("location") is not None:
            # Every alert, open or not, is judged by location, so the row's
            # not-open count is this entry's own; an alert in another file
            # is ruled out without reading it.
            kept = []
            for a in mine:
                try:
                    if _in_location(entry["location"], a, api, cache):
                        kept.append(a)
                except ReadError:
                    # T-MF41: never a file-level match on a failed read;
                    # the alert is left as it is and the run fails.
                    unreadable.append(a)
            mine = kept
        opened = [a for a in mine if _is_open(a)]
        claimed.update(a["number"] for a in opened)
        claimed.update(a["number"] for a in unreadable if _is_open(a))
        outcome, detail = entry_verdict(entry, verdicts, verdicts_error)
        if outcome == "unproven":
            # T-MF106: a precondition that could not prove its fact (exit 3)
            # is held for the owner: nothing of it is dismissed (T-MF69),
            # and it is reported, not failed, so the scheduled run is not
            # red every day for something only the owner can settle.
            result["held"].append(entry["id"])
        if unreadable or outcome not in ("pass", "unproven"):
            # Fail closed, in one place (T-MF92): an unreadable alert, or
            # a fail or unevaluable outcome (with or without an open alert
            # to leave open: the decided fact no longer holds or cannot be
            # evaluated, FR-005, SC-004), fails the run.
            result["failed"] = True
        shown = outcome if outcome == "pass" else f"{outcome} ({detail})"
        if outcome == "unproven":
            shown += "; held for the owner"
        # T-MF140: a valid entry of a rule that also has a malformed entry
        # claims its alerts (so they are not reported as the malformed
        # entry's), but spec 138 FR-013 forbids any dismissal for that rule.
        held_by_rule = entry["rule_id"] in malformed_rules
        if held_by_rule:
            shown += ("; not dismissed: this rule has a malformed entry "
                      "(spec 138 FR-013)")
        if not opened and not unreadable:
            if outcome != "pass":
                result["rules"].append({
                    "entry": entry["id"], "rule_id": entry["rule_id"],
                    "precondition": shown, "alerts": [],
                    "not_open": sum(1 for a in mine if not _is_open(a))})
            continue
        row = {"entry": entry["id"], "rule_id": entry["rule_id"],
               "precondition": shown, "alerts": []}
        result["rules"].append(row)
        for alert in unreadable:
            row["alerts"].append((alert["number"], "left-open:location-unreadable"
                                  if _is_open(alert)
                                  else "untouched:location-unreadable"))
        for alert in opened:
            # A fail or unevaluable outcome has already failed the run, and
            # an unproven one is held for the owner (above).
            n = alert["number"]
            if held_by_rule:
                row["alerts"].append((n, "left-open:rule-has-malformed-entry"))
            elif outcome == "fail":
                row["alerts"].append((n, "left-open:precondition-failed"))
            elif outcome == "unproven":
                # T-MF69: never dismissed; held for the owner.
                row["alerts"].append((n, "left-open:precondition-unproven"))
            elif outcome != "pass":
                row["alerts"].append((n, "left-open:precondition-unevaluable"))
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
    # T-MF140: a malformed entry's row lists only the open alerts of its
    # rule that no valid entry claimed; a claimed one is reported on the
    # valid entry's row (above).
    for rule in sorted(malformed_rules):
        opened = [a for a in alerts if _rule(a) == rule and _is_open(a)
                  and a["number"] not in claimed]
        if opened:
            result["rules"].append({
                "entry": ", ".join(sorted(
                    {p["entry"] for p in problems if p["rule_id"] == rule})),
                "rule_id": rule, "precondition": "not run",
                "alerts": [(a["number"], "left-open:malformed-entry")
                           for a in opened]})
    # An open alert of a rule with a valid entry that no entry claimed is
    # unmatched by location, whether or not the rule also has a malformed
    # entry (T-MF140).
    for alert in alerts:
        if _is_open(alert) and _rule(alert) in registered \
                and alert["number"] not in claimed:
            result["location_unmatched"] += 1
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
    if result.get("verdicts_error"):
        lines.append(f"- **verdicts file rejected**: {result['verdicts_error']}"
                     "; every entry is unevaluable and nothing is dismissed")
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
    if result["unregistered"] is None:
        lines.append("Unregistered open alerts left untouched: not listed "
                     "(the register is empty, so no alert was read)")
    else:
        lines.append(f"Unregistered open alerts left untouched: "
                     f"{result['unregistered']}")
    lines.append("Open alerts of a registered rule left unmatched by "
                 f"location: {result.get('location_unmatched', 0)}")
    if result.get("held"):
        lines.append("Held for the owner (precondition unproven, nothing "
                     f"dismissed): {', '.join(result['held'])}")
    lines.append(f"Outcome: {'failed' if result['failed'] else 'ok'}")
    return "\n".join(lines) + "\n"


def load_verdicts(path, digest, commit, entries):
    """(verdicts, None) or ({}, why the file was rejected)."""
    if not path:
        return {}, "no verdicts path (VERDICTS_DIR is empty)"
    try:
        return read_verdicts(path, digest, commit, entries), None
    except VerdictsError as exc:
        return {}, str(exc)


def empty_result(verdicts_error=None):
    return {"rules": [], "problems": [], "unregistered": None,
            "location_unmatched": 0,
            "failed": bool(verdicts_error), "verdicts_error": verdicts_error,
            "check_notes": []}


def main(argv=None, env=None, api=None):
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", default=str(DEFAULT_REGISTER))
    ap.add_argument("--verdicts", help="verdicts file (default: "
                    "$VERDICTS_DIR/" + VERDICTS_FILE + ")")
    ap.add_argument("--alerts-json")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    deadline = time.monotonic() + DISMISS_BUDGET

    if is_paused(env):
        emit(render(None, paused=True), env)
        return 0
    try:
        data, digest = read_register(args.register)
    except RegisterError as exc:
        emit(render(None, error=str(exc)), env)
        return 1
    entries, problems = validate_register(data)
    path = args.verdicts
    if not path and env.get("VERDICTS_DIR"):
        path = os.path.join(env["VERDICTS_DIR"], VERDICTS_FILE)
    verdicts, verdicts_error = load_verdicts(
        path, digest, env.get("CHECKOUT_COMMIT", ""), entries)
    if not data:
        result = empty_result(verdicts_error)
        emit(render(result), env)
        return 1 if result["failed"] else 0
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
    result = process(entries, problems, alerts, api, args.dry_run, verdicts,
                     verdicts_error)
    emit(render(result), env)
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

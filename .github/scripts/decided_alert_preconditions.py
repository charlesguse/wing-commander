#!/usr/bin/env python3
"""The preconditions half of the decided-alert dismissal (spec 138).

Runs in dismiss-decided-alerts.yml's `preconditions` job, which holds
`contents: read` and no credential (owner decision, 2026-12-03): no token,
secret or id-token in any env, no `environment:`. That job boundary, not an
environment scrub, is what keeps a register entry's precondition away from
the `security-events: write` token, which only the `dismiss` job holds
(verify-dismiss-decided-alerts.py and Gate 152's CREDENTIAL_FREE_JOBS hold
the shape).

Reads the register `.github/decided-alert-classes.json`, validates it
through wc_decided_alert_register (the one home of the format), and runs
every valid entry's precondition (argv, no shell, from the repository root,
600 s each, all of them within PRECONDITION_BUDGET). Writes the verdicts
file, one record per valid entry, tied to the register's sha256 and to the
commit the job checked out ($CHECKOUT_COMMIT, the checkout step's `commit`
output), to $VERDICTS_DIR/verdicts.json (or --out), for the workflow to
upload as an artifact. An empty register writes an empty verdicts file. While the pause
switch is on it runs nothing and writes an empty verdicts file.

Exit 0 when the verdicts file was written, whatever the verdicts: a failed
precondition is the `dismiss` job's to report, and failing here would skip
the dismissals other entries earned. Exit 1 when the register cannot be
read or the file cannot be written; the `dismiss` job is then skipped and
the run is red; also exit 1, not paused, when $CHECKOUT_COMMIT is not a
commit SHA. Stdlib only. Contract:
specs/138-auto-dismiss-decided-alerts/contracts/register-and-script.md.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# The register path, its format and the verdicts file have one home
# (CLAUDE.md "Shared logic has exactly one home").
from wc_decided_alert_register import (  # noqa: E402
    BUDGET_SPENT, COMMIT_RE, REGISTER_PATH, UNPROVEN_EXIT, VERDICTS_FILE,
    RegisterError, emit, is_paused, read_register, validate_register, verdicts_document)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTER = REPO_ROOT / REGISTER_PATH
PRECONDITION_TIMEOUT = 600
# All of a run's preconditions together stay under the `preconditions`
# job's timeout (verify-dismiss-decided-alerts.py holds the two together),
# so a hanging precondition ends as unevaluable and the verdicts file and
# summary are still written.
PRECONDITION_BUDGET = 15 * 60
# The digest a paused run writes when the register cannot be read: it
# matches no register, so a `dismiss` job that is not paused rejects it.
NO_DIGEST = "0" * 64
# Likewise the commit a paused run writes when it was given none.
NO_COMMIT = "0" * 40


def run_precondition(argv, timeout=PRECONDITION_TIMEOUT, cwd=None, env=None,
                     preexec_fn=None):
    """Return (verdict, detail): ('pass', 'exit status 0'), ('fail',
    'exit status 1'), ('unproven', 'exit status 3'), or 'unevaluable' when
    it cannot start, times out,
    loses its exit status or exits with any other status. Never raises.
    `cwd` (default the repository root), `env` and `preexec_fn` let a
    caller confine the child (alert_proposals_precondition.py, T-MF47)."""
    try:
        # Output goes to DEVNULL and the child leads its own process group,
        # so a timeout kills grandchildren too and no pipe can keep us waiting.
        proc = subprocess.Popen(argv, cwd=REPO_ROOT if cwd is None else cwd,
                                env=env, preexec_fn=preexec_fn, shell=False,
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL,
                                start_new_session=True)
    except (OSError, ValueError, subprocess.SubprocessError):
        return "unevaluable", "could not start"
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
        return "unevaluable", "exit status lost"
    try:  # also reaps grandchildren a normally-exiting precondition left
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    code = proc.wait()
    if timed_out:
        return "unevaluable", "timed out"
    detail = "exit status {0}".format(code)
    if code == 0:
        return "pass", detail
    if code == 1:
        return "fail", detail
    if code == UNPROVEN_EXIT:
        # Ran, and could not prove its fact either way (spec 150, T-MF69):
        # its own outcome, never a pass and never a settled fail.
        return "unproven", detail
    return "unevaluable", detail


def evaluate(entries, timeout=PRECONDITION_TIMEOUT, deadline=None, run=None):
    """[(entry_id, verdict, detail)] for every valid entry, in order.
    `deadline` (time.monotonic()) bounds all precondition time together.
    `run(argv, timeout)` replaces run_precondition when given."""
    run = run or run_precondition
    records = []
    for entry in entries:
        left = timeout if deadline is None else min(
            timeout, deadline - time.monotonic())
        if left <= 0:
            verdict, detail = "unevaluable", BUDGET_SPENT
        else:
            verdict, detail = run(entry["precondition"], left)
        records.append((entry["id"], verdict, detail))
    return records


def write_verdicts(path, digest, commit, records):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(verdicts_document(digest, commit, records),
                               indent=2)
                    + "\n", encoding="utf-8")


def render(records=None, problems=(), paused=False, error=None):
    lines = ["## Decided alert preconditions", ""]
    if paused:
        lines.append("paused: `WING_COMMANDER_DECIDED_ALERTS_PAUSED` is set; "
                     "no precondition run.")
        return "\n".join(lines) + "\n"
    if error:
        lines.append("**FAILED**: {0}".format(error))
        return "\n".join(lines) + "\n"
    for p in problems:
        lines.append("- **malformed entry** `{0}`: {1} (not run; the dismiss "
                     "job reports it)".format(p["entry"], p["message"]))
    if not records:
        lines.append("No valid register entry: no precondition run.")
    for rule, verdict, detail in records or []:
        lines.append("- entry `{0}`: {1} ({2})".format(rule, verdict, detail))
    return "\n".join(lines) + "\n"


def main(argv=None, env=None, timeout=PRECONDITION_TIMEOUT):
    env = os.environ if env is None else env
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", default=str(DEFAULT_REGISTER))
    ap.add_argument("--out", help="verdicts file (default: "
                    "$VERDICTS_DIR/" + VERDICTS_FILE + ")")
    args = ap.parse_args(argv)
    deadline = time.monotonic() + PRECONDITION_BUDGET

    out = args.out
    if not out and env.get("VERDICTS_DIR"):
        out = os.path.join(env["VERDICTS_DIR"], VERDICTS_FILE)
    if not out:
        emit(render(error="no verdicts path (VERDICTS_DIR is empty)"), env)
        return 1
    paused = is_paused(env)
    commit = env.get("CHECKOUT_COMMIT", "")
    if not COMMIT_RE.fullmatch(commit):
        if not paused:
            emit(render(error="no checkout commit (CHECKOUT_COMMIT is not a "
                        "commit SHA)"), env)
            return 1
        commit = NO_COMMIT
    try:
        data, digest = read_register(args.register)
    except RegisterError as exc:
        if not paused:
            emit(render(error=str(exc)), env)
            return 1
        data, digest = [], NO_DIGEST
    if paused:
        records, problems = [], []
    else:
        entries, problems = validate_register(data)
        records = evaluate(entries, timeout, deadline)
    try:
        write_verdicts(out, digest, commit, records)
    except OSError as exc:
        emit(render(error="verdicts file not written: {0}".format(exc)), env)
        return 1
    emit(render(records, problems, paused=paused), env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

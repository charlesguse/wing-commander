#!/usr/bin/env python3
"""The `publish` job's entry point (spec 150, FR-008, FR-011, FR-012b,
FR-013). Holds the App token and no model credential.

For each selected class it reads the agent's proposal as data
(alert_proposal.check), the precondition verdict for a register entry, and
opens a DRAFT pull request only. It never merges, approves or dismisses.
Writes `outcomes.json` into $HANDOFF_DIR: one outcome per selected class:
  proposed-remediation | proposed-register | needs-owner |
  failure | settle:<reason> | publish-failed (changes no record) |
  already-open | already-merged (a PR holds the branch: nothing pushed,
  changes no record, not counted as proposed).
Stdlib only; git and gh I/O is `Api`. No alert number in any text.
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_proposal  # noqa: E402
from wc_decided_alert_register import emit  # noqa: E402

LABEL = "alert-proposal"
# A PR already holds the class's branch: skipped, nothing pushed, no record
# change, not counted as proposed (T-MF100, T-MF102).
ALREADY_OPEN = "already-open"
ALREADY_MERGED = "already-merged"
SKIPPED = (ALREADY_OPEN, ALREADY_MERGED)


class ApiError(RuntimeError):
    """A git or gh call that could not run or finish (timeout, no binary):
    the affected class is `publish-failed`, the run goes on (T-MF25)."""


class Api:
    """The only place that runs git and gh."""

    _base = None

    def _run(self, args, stdin=None, env=None):
        try:
            proc = subprocess.run(args, input=stdin, capture_output=True,
                                  text=True, check=False, timeout=180,
                                  env=env)
        except (subprocess.SubprocessError, OSError) as exc:
            raise ApiError("{0} did not finish: {1}".format(
                args[0:2], type(exc).__name__))
        return proc.returncode, proc.stdout, proc.stderr

    def _cleanup(self, args):
        try:
            self._run(args)
        except ApiError:
            pass  # the next class's `checkout -B` starts from the base

    @staticmethod
    def push_env(environ=None):
        """Environment carrying the push credential for ONE call: git reads
        GIT_CONFIG_* from the environment, so nothing is written to
        .git/config and the token is not in argv."""
        environ = os.environ if environ is None else environ
        env = dict(environ)
        token = environ.get("GH_TOKEN", "")
        if token:
            raw = "x-access-token:{0}".format(token).encode("utf-8")
            header = "AUTHORIZATION: basic {0}".format(
                base64.b64encode(raw).decode("ascii"))
            env["GIT_CONFIG_COUNT"] = "1"
            env["GIT_CONFIG_KEY_0"] = "http.https://github.com/.extraheader"
            env["GIT_CONFIG_VALUE_0"] = header
        return env

    def applies(self, patch):
        return self._run(["git", "apply", "--check", "-"], patch)[0] == 0

    def open_draft(self, branch, patch, title, body):
        """(ok, detail). Branch from the default branch's commit captured at
        the first call, and leave the tree clean for the next class."""
        if self._base is None:
            rc, out, _ = self._run(["git", "rev-parse", "HEAD"])
            self._base = out.strip() if rc == 0 else None
        if not self._base:
            return False, "no base commit"
        try:
            return self._open(branch, patch, title, body)
        finally:
            self._cleanup(["git", "reset", "--hard", "-q", self._base])
            self._cleanup(["git", "clean", "-fdq"])
            self._cleanup(["git", "checkout", "-q", "--detach", self._base])

    def _open(self, branch, patch, title, body):
        # T-MF88/T-MF100: a branch with an open or a merged PR is never
        # pushed. That PR already carries this class and fingerprint (both
        # are in the branch name, T-MF87), so the class is skipped, not
        # failed: a failure here would recur on every daily run. The skip
        # is its own outcome (T-MF102), never counted as proposed. A list
        # that errors or cannot be read is a failure, never a push.
        rc, out, _ = self._run(["gh", "pr", "list", "--head", branch,
                                "--state", "all", "--limit", "1000",
                                "--json", "state"])
        if rc != 0:
            return False, "PR check failed"
        try:
            prs = json.loads(out)
        except ValueError:
            return False, "PR check unreadable"
        if not isinstance(prs, list) or not all(
                isinstance(p, dict) and isinstance(p.get("state"), str)
                for p in prs):
            return False, "PR check unreadable"
        states = {p["state"].upper() for p in prs}
        if "MERGED" in states:
            return True, ALREADY_MERGED
        if "OPEN" in states:
            return True, ALREADY_OPEN
        # The label is created here: nothing else creates it, and a missing
        # label would fail the PR after the branch is pushed.
        self._run(["gh", "label", "create", LABEL, "--force", "--description",
                   "Draft proposal from the alert agent"])
        steps = [(["git", "checkout", "-B", branch, self._base], None, None),
                 (["git", "apply", "--index", "-"], patch, None),
                 (["git", "commit", "-m", title], None, None),
                 (["git", "push", "--force", "origin", branch], None,
                  self.push_env()),
                 (["gh", "pr", "create", "--draft", "--label", LABEL,
                   "--head", branch, "--title", title, "--body", body],
                  None, None)]
        for args, stdin, env in steps:
            rc, _, err = self._run(args, stdin, env)
            if rc != 0:
                return False, "{0} failed".format(args[0:2])
        return True, ""


def branch_name(key, fp):
    """`alert-proposal/<class_key>-<fingerprint>` (T-MF87): a re-diagnosed
    class whose fingerprint changed gets a new branch, so the draft written
    for the old fingerprint is never overwritten."""
    return "alert-proposal/{0}-{1}".format(key, fp)


def load_proposal(proposals_dir, key):
    """(object, None) or (None, reason): a missing or unparseable file is a
    failure (FR-012b), not a shape refusal."""
    path = os.path.join(proposals_dir, key + ".json")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), None
    except (OSError, ValueError) as exc:
        return None, "output unreadable: {0}".format(type(exc).__name__)


VERDICTS = ("pass", "fail", "unproven", "unevaluable")


def load_verdicts(path, dropped=None):
    """{class_key: verdict} from the precondition job's verdicts file. Each
    record is validated on its own (T-MF114): a record that is not an
    object with a string `class_key` and a known `verdict`, or whose class
    has more than one record, is dropped and counted in `dropped` (a list
    the caller reports), and the valid ones are kept. A class whose record
    was dropped has no verdict, so publish fails it closed. A missing file
    (the precondition job was skipped) gives {} with no note; a file that
    exists but cannot be read or is not valid JSON gives {} with a note
    naming why (T-MF119), so each register-entry class fails as a
    retryable `failure`. One that is not an array gives {} with a note."""
    dropped = [] if dropped is None else dropped
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        dropped.append("the verdicts file cannot be read ({0})".format(
            type(exc).__name__))
        return {}
    except ValueError:
        dropped.append("the verdicts file is not valid JSON")
        return {}
    if not isinstance(data, list):
        dropped.append("the verdicts file is not an array")
        return {}
    seen, out = {}, {}
    for n, rec in enumerate(data):
        ok = (isinstance(rec, dict) and isinstance(rec.get("class_key"), str)
              and rec.get("verdict") in VERDICTS)
        if not ok:
            dropped.append("record {0} is malformed".format(n))
            continue
        seen.setdefault(rec["class_key"], []).append(n)
        out[rec["class_key"]] = rec["verdict"]
    for key, at in seen.items():
        if len(at) > 1:
            out.pop(key)
            dropped.append("records {0} repeat one class".format(
                ", ".join(str(n) for n in at)))
    return out


def process(selected, proposals_dir, verdicts, api):
    """Outcomes, one per selected class. There is no staleness check: this
    job holds no code-scanning permission and does not re-read open alerts
    (T-MF17), so a class fixed after `read` can still get a draft, which
    the owner closes (recorded settled)."""
    outcomes = []
    for cls in selected:
        key, fp = cls["class_key"], cls["fingerprint"]
        out = {"class_key": key, "fingerprint": fp}
        outcomes.append(out)
        obj, why = load_proposal(proposals_dir, key)
        if obj is None:
            out["outcome"] = "failure"
            continue
        # The proposal must name the class its file was written for
        # (T-MF21): a file for class A naming class B is refused as shape.
        verdict = alert_proposal.check(obj, {key}, {key: cls["location"]})
        if not verdict["ok"]:
            out["outcome"] = ("failure" if verdict["settle"] is None
                              else "settle:" + verdict["settle"])
            continue
        kind = verdict["kind"]
        if kind == "needs_owner":
            out["outcome"] = "needs-owner"
            continue
        if kind == "register_entry" and verdicts.get(key) == "unproven":
            # T-MF69: a precondition that could not prove its fact opens no
            # register-entry PR. The class is the owner's: `needs-owner`
            # maps to `settle:owner` in alert_proposals_record.py, so the
            # class is held for the owner until its fingerprint changes.
            out["outcome"] = "needs-owner"
            continue
        if kind == "register_entry" and verdicts.get(key) != "pass":
            # Only a precondition that ran and failed settles the class
            # (FR-012a). One that could not be evaluated (timed out, or no
            # verdict because the precondition job never wrote one) is a
            # transient failure: retried once under FR-012b, not settled.
            out["outcome"] = ("settle:precondition"
                              if verdicts.get(key) == "fail" else "failure")
            continue
        try:
            applies = api.applies(obj["patch"])
        except ApiError:
            out["outcome"] = "publish-failed"
            continue
        if not applies:
            out["outcome"] = "settle:shape"
            continue
        try:
            title = alert_proposal.title(cls["rule_id"],
                                         cls["location"].get("file"))
            body = alert_proposal.body(cls, obj)
        except alert_proposal.AlertNumberError:
            out["outcome"] = "settle:shape"
            continue
        try:
            ok, detail = api.open_draft(branch_name(key, fp), obj["patch"],
                                        title, body)
        except ApiError:
            ok, detail = False, ""
        if ok and detail in SKIPPED:
            out["outcome"] = detail
            continue
        out["outcome"] = ("proposed-remediation" if kind == "remediation"
                          else "proposed-register") if ok else "publish-failed"
    return outcomes


def main(argv=None, env=None, api=None):
    env = os.environ if env is None else env
    out_dir = env.get("HANDOFF_DIR", "")
    proposals = env.get("PROPOSALS_DIR", "")
    if not out_dir or not proposals:
        emit("**FAILED**: HANDOFF_DIR or PROPOSALS_DIR is empty\n", env)
        return 1
    try:
        sel = alert_proposal.read_handoff(
            os.path.join(out_dir, "selection.json"),
            ["selected", "skipped", "record"])
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    dropped = []
    verdicts = load_verdicts(
        os.path.join(out_dir, "precondition-verdicts.json"), dropped)
    outcomes = process(sel["selected"], proposals, verdicts, api or Api())
    alert_proposal.write_handoff(os.path.join(out_dir, "outcomes.json"),
                                 {"outcomes": outcomes})
    if dropped:
        # T-MF114: a malformed verdict record is dropped alone and named
        # here; its class has no verdict and fails closed. T-MF119: so is an
        # unreadable or unparseable verdicts file.
        emit(alert_proposal.assert_no_alert_numbers(
            "## Alert proposals: publish\n\n- precondition verdict records "
            "dropped: {0} ({1}); their classes have no verdict and are not "
            "proposed\n".format(len(dropped), "; ".join(dropped))), env)
    return 1 if any(o["outcome"] == "publish-failed" for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())

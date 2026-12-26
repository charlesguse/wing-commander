#!/usr/bin/env python3
"""The `publish` job's entry point (spec 150, FR-008, FR-011, FR-012b,
FR-013). Holds the App token and no model credential.

For each selected class it reads the agent's proposal as data
(alert_proposal.check), the sandbox verdict for a register entry (only from
the sandbox job's outputs, `sandbox_passes`), and opens a DRAFT pull
request only. It never merges, approves or dismisses. Its branch push is
leased on the ref it read, and a branch carrying a commit it did not write is
never pushed (T-MF161).
The selection and each proposal are read only when their sha256 matches
the producing job's output (alert_artifact_digest, T-MF149).
Writes `outcomes.json` into $HANDOFF_DIR as it goes (T-MF153):
`attempted`, each class it began, and `outcomes`, one per class finished:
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
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_artifact_digest as digest  # noqa: E402
import alert_proposal  # noqa: E402
from wc_decided_alert_register import emit  # noqa: E402

LABEL = "alert-proposal"
# A PR already holds the class's branch: skipped, nothing pushed, no record
# change, not counted as proposed (T-MF100, T-MF102).
ALREADY_OPEN = "already-open"
ALREADY_MERGED = "already-merged"
SKIPPED = (ALREADY_OPEN, ALREADY_MERGED)
# T-MF161: the class's branch carries a commit this workflow did not write,
# or moved between the read and the leased push: nothing is pushed, and the
# class is a retryable `failure`.
RETRYABLE = "retryable"
LEASE_REJECTED = re.compile(r"stale info|\[rejected\]")


class ApiError(RuntimeError):
    """A git or gh call that could not run or finish (timeout, no binary):
    the affected class is `publish-failed`, the run goes on (T-MF25)."""


class Api:
    """The only place that runs git and gh."""

    _base = None

    def __init__(self, cwd=None):
        # T-MF145a: every git and gh call runs in the sandbox-base tree
        # (BASE_DIR); this script itself runs from the trusted checkout.
        self._cwd = cwd or None

    def _run(self, args, stdin=None, env=None):
        try:
            proc = subprocess.run(args, input=stdin, capture_output=True,
                                  text=True, check=False, timeout=180,
                                  env=env, cwd=self._cwd)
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

    def head(self):
        """The checked-out commit, or "" when it cannot be read."""
        rc, out, _ = self._run(["git", "rev-parse", "HEAD"])
        return out.strip() if rc == 0 else ""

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
        # T-MF161: no PR holds the branch, but the branch itself may exist
        # (an earlier run whose PR creation failed, or a maintainer's
        # commits). Its ref is read now and the push is leased on it, so a
        # push never overwrites what was not seen here, and a branch
        # carrying any commit this workflow did not write is never pushed.
        ok, observed = self._remote_sha(branch)
        if not ok:
            return False, "branch check failed"
        if observed:
            ours = self._only_ours(observed)
            if ours is None:
                return False, "branch history unreadable"
            if not ours:
                return False, RETRYABLE
        # The label is created here: nothing else creates it, and a missing
        # label would fail the PR after the branch is pushed.
        self._run(["gh", "label", "create", LABEL, "--force", "--description",
                   "Draft proposal from the alert agent"])
        lease = "--force-with-lease=refs/heads/{0}:{1}".format(branch, observed)
        steps = [(["git", "checkout", "-B", branch, self._base], None, None),
                 (["git", "apply", "--index", "-"], patch, None),
                 (["git", "commit", "-m", title], None, None),
                 (["git", "push", lease, "origin",
                   "{0}:refs/heads/{0}".format(branch)], None,
                  self.push_env()),
                 (["gh", "pr", "create", "--draft", "--label", LABEL,
                   "--head", branch, "--title", title, "--body", body],
                  None, None)]
        for args, stdin, env in steps:
            rc, _, err = self._run(args, stdin, env)
            if rc != 0:
                if args[:2] == ["git", "push"] and LEASE_REJECTED.search(
                        err or ""):
                    # The branch moved after it was read: retry next run.
                    return False, RETRYABLE
                return False, "{0} failed".format(args[0:2])
        return True, ""

    def _remote_sha(self, branch):
        """(ok, sha). sha is the remote branch's commit, or "" when the
        branch does not exist; ok is False when the listing failed or could
        not be read (then nothing is pushed)."""
        ref = "refs/heads/" + branch
        rc, out, _ = self._run(["git", "ls-remote", "--heads", "origin", ref],
                               None, self.push_env())
        if rc != 0:
            return False, ""
        lines = [ln for ln in (out or "").splitlines() if ln.strip()]
        if not lines:
            return True, ""
        m = re.fullmatch(r"([0-9a-f]{40})\t(\S+)", lines[0].strip())
        if len(lines) != 1 or not m or m.group(2) != ref:
            return False, ""
        return True, m.group(1)

    @staticmethod
    def identity(environ=None):
        """This workflow's (author name, author email, committer name,
        committer email), from the step's git identity; None when any is
        unset, so no existing commit can be taken for ours."""
        environ = os.environ if environ is None else environ
        ident = tuple(environ.get(k, "") for k in (
            "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME",
            "GIT_COMMITTER_EMAIL"))
        return ident if all(ident) else None

    def _only_ours(self, sha):
        """True when every commit the remote branch at `sha` has beyond the
        base was authored and committed by this workflow; False when any
        was not; None when the comparison cannot be read."""
        rc, out, _ = self._run(["gh", "api",
                                "repos/{{owner}}/{{repo}}/compare/{0}...{1}"
                                .format(self._base, sha)])
        if rc != 0:
            return None
        try:
            data = json.loads(out)
            commits, total = data["commits"], data["total_commits"]
        except (ValueError, TypeError, KeyError):
            return None
        if not isinstance(commits, list) or type(total) is not int:
            return None
        if total != len(commits):
            return False  # a listing cut short is not proof
        ident = self.identity()
        for c in commits:
            try:
                author = c["commit"]["author"]
                committer = c["commit"]["committer"]
                seen = (author["name"], author["email"], committer["name"],
                        committer["email"])
            except (TypeError, KeyError):
                return None
            if ident is None or seen != ident:
                return False
        return True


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


SLOTS = 10  # the sandbox job's outputs v0..v9 (alert_class.CAP legs)
PASSED = "success"
_KEY = re.compile(r"^[0-9a-f]{16}$")
_ENTRY = re.compile(r"^[a-z0-9-]+$")


def sandbox_passes(plan_text, outputs_text, dropped=None):
    """{class_key: entry_id} for each sandbox leg whose untrusted step
    succeeded (T-MF124 to T-MF126). The only source is the sandbox job's
    outputs (`toJSON(needs.sandbox.outputs)`), each `v<slot>` being
    `<key>:<entry>:<steps.run.outcome>`, bound to the precondition job's
    matrix (`needs.precondition.outputs.matrix`): a leg passes only when its
    own slot's output is exactly its key, its entry and `success`. Failure,
    cancelled, skipped, a timeout or a missing output is not a pass
    (T-MF125). No file is read. An unreadable plan or outputs value is
    noted in `dropped` and passes nothing."""
    dropped = [] if dropped is None else dropped
    try:
        legs = json.loads(plan_text or "[]")
    except ValueError:
        dropped.append("the sandbox matrix is not valid JSON")
        return {}
    try:
        outputs = json.loads(outputs_text or "{}")
    except ValueError:
        dropped.append("the sandbox outputs are not valid JSON")
        return {}
    if not isinstance(legs, list) or not isinstance(outputs, dict):
        dropped.append("the sandbox matrix or outputs have the wrong shape")
        return {}
    out, seen = {}, {}
    for n, leg in enumerate(legs):
        ok = (isinstance(leg, dict)
              and set(leg) == {"slot", "key", "entry", "sha"}
              and type(leg["slot"]) is int and 0 <= leg["slot"] < SLOTS
              and leg["slot"] == n and isinstance(leg["key"], str)
              and _KEY.fullmatch(leg["key"]) is not None
              and isinstance(leg["entry"], str)
              and _ENTRY.fullmatch(leg["entry"]) is not None)
        if not ok:
            dropped.append("sandbox leg {0} is malformed".format(n))
            continue
        seen.setdefault(leg["key"], []).append(n)
        want = "{0}:{1}:{2}".format(leg["key"], leg["entry"], PASSED)
        if outputs.get("v{0}".format(leg["slot"])) == want:
            out[leg["key"]] = leg["entry"]
    for key, at in seen.items():
        if len(at) > 1:
            out.pop(key, None)
            dropped.append("sandbox legs {0} repeat one class".format(
                ", ".join(str(n) for n in at)))
    return out


def base_matches(api, base):
    """True only when the sandbox's base commit is known and is exactly the
    commit this job checked out (T-MF142). An unreadable HEAD is a
    mismatch."""
    if not isinstance(base, str) or not re.fullmatch(r"[0-9a-f]{40}", base):
        return False
    try:
        return api.head() == base
    except ApiError:
        return False


def judge(cls, proposals_dir, verdicts, api, base="", digests=None,
          dropped=None):
    """One selected class's outcome. `digests` ({class_key: sha256}, from
    the agent job's outputs) is checked before the proposal is read when it
    is given: a proposal file whose digest is missing or different is a
    retryable failure, never read (T-MF149)."""
    key, fp = cls["class_key"], cls["fingerprint"]
    if digests is not None:
        path = os.path.join(proposals_dir, key + ".json")
        why = digest.mismatch(path, digests.get(key))
        if why and os.path.lexists(path):
            if dropped is not None:
                dropped.append("a proposal was refused: {0}".format(why))
            return "failure"
    obj, why = load_proposal(proposals_dir, key)
    if obj is None:
        return "failure"
    # The proposal must name the class its file was written for
    # (T-MF21): a file for class A naming class B is refused as shape.
    verdict = alert_proposal.check(obj, {key}, {key: cls["location"]})
    if not verdict["ok"]:
        if verdict["detail"] == alert_proposal.KIND_REFUSAL and dropped is not None:
            # Spec 150 US3 scenario 5: a kind outside the three settles the
            # class and the run is visibly unsuccessful (main's `refused`).
            dropped.append("a proposal was refused: {0}".format(
                verdict["detail"]))
        return ("failure" if verdict["settle"] is None
                else "settle:" + verdict["settle"])
    kind = verdict["kind"]
    if kind == "needs_owner":
        return "needs-owner"
    if kind == "register_entry" and verdicts.get(key) != obj["entry_id"]:
        # T-MF125/T-MF130: only a sandbox leg that succeeded for this
        # class AND this entry is a pass. Anything else -- the script
        # failed, timed out or was cancelled, the leg was skipped, the
        # sandbox or precondition job faulted, the output is missing --
        # is not proven: a retryable failure (FR-012b), never a PR.
        return "failure"
    if kind == "register_entry" and not base_matches(api, base):
        # T-MF142: the verdict holds only for the commit the sandbox
        # ran on; any other checkout is not proven.
        return "failure"
    try:
        applies = api.applies(obj["patch"])
    except ApiError:
        return "publish-failed"
    if not applies:
        # A register entry proven on this very commit that no longer
        # applies is a retryable failure (T-MF142); a remediation patch
        # that does not apply is refused as shape.
        return "failure" if kind == "register_entry" else "settle:shape"
    try:
        title = alert_proposal.title(cls["rule_id"],
                                     cls["location"].get("file"))
        body = alert_proposal.body(cls, obj)
    except alert_proposal.AlertNumberError:
        return "settle:shape"
    try:
        ok, detail = api.open_draft(branch_name(key, fp), obj["patch"],
                                    title, body)
    except ApiError:
        ok, detail = False, ""
    if ok and detail in SKIPPED:
        return detail
    if not ok and detail == RETRYABLE:
        return "failure"  # T-MF161: a foreign commit, or a lost lease
    return ("proposed-remediation" if kind == "remediation"
            else "proposed-register") if ok else "publish-failed"


def process(selected, proposals_dir, verdicts, api, base="", digests=None,
            dropped=None, sink=None):
    """Outcomes, one per selected class. There is no staleness check: this
    job holds no code-scanning permission and does not re-read open alerts
    (T-MF17), so a class fixed after `read` can still get a draft, which
    the owner closes (recorded settled).

    `base` is the commit the sandbox ran each precondition on (the
    precondition job's `base` output). A register entry is published only
    from exactly that commit, and only when its patch applies there; a
    mismatch or a failing `git apply --check` is a retryable failure
    (FR-012b), never a draft (T-MF142).

    `sink(attempted, outcomes)` is called before each class is judged (the
    class is then `attempted`) and after its outcome is known, so an
    exception on class N leaves classes 1..N-1 recorded and N attempted
    with no outcome (T-MF152, T-MF153)."""
    outcomes, attempted = [], []
    for cls in selected:
        key, fp = cls["class_key"], cls["fingerprint"]
        attempted.append({"class_key": key, "fingerprint": fp})
        if sink is not None:
            sink(attempted, outcomes)
        outcomes.append({"class_key": key, "fingerprint": fp,
                         "outcome": judge(cls, proposals_dir, verdicts, api,
                                          base, digests, dropped)})
        if sink is not None:
            sink(attempted, outcomes)
    return outcomes


def outcomes_writer(path):
    """A `process` sink writing {"outcomes", "attempted"} to `path`, each
    time whole: written beside it and renamed into place."""
    def write(attempted, outcomes):
        tmp = path + ".tmp"
        alert_proposal.write_handoff(tmp, {"outcomes": outcomes,
                                           "attempted": attempted})
        os.replace(tmp, path)
    return write


def main(argv=None, env=None, api=None):
    env = os.environ if env is None else env
    out_dir = env.get("HANDOFF_DIR", "")
    proposals = env.get("PROPOSALS_DIR", "")
    if not out_dir or not proposals:
        emit("**FAILED**: HANDOFF_DIR or PROPOSALS_DIR is empty\n", env)
        return 1
    selection = os.path.join(out_dir, "selection.json")
    # T-MF149: the selection is read only when it is the file select
    # uploaded (its digest in select's outputs). Nothing is attempted, and
    # no outcomes.json is written, when it is not.
    why = digest.mismatch(selection, env.get("SELECTION_SHA256", ""))
    if why:
        emit("**FAILED**: the selection was refused ({0}); nothing is "
             "published\n".format(why), env)
        return 1
    try:
        sel = alert_proposal.read_handoff(
            selection, ["selected", "skipped", "record"])
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    dropped = []
    # T-MF126: the verdicts' only source is the sandbox job's outputs; any
    # file in the handoff directory is ignored.
    verdicts = sandbox_passes(env.get("SANDBOX_PLAN", ""),
                              env.get("SANDBOX_OUTPUTS", ""), dropped)
    digests = digest.proposal_digests(env.get("PROPOSAL_DIGESTS", ""),
                                      dropped)
    sink = outcomes_writer(os.path.join(out_dir, "outcomes.json"))
    sink([], [])
    outcomes = process(sel["selected"], proposals, verdicts,
                       api or Api(env.get("BASE_DIR", "")),
                       env.get("SANDBOX_BASE", ""), digests, dropped, sink)
    if dropped:
        # A malformed sandbox leg or output, or a proposal whose digest does
        # not match the agent job's, is dropped and named here; its class
        # has no verdict or no proposal and fails closed.
        emit(alert_proposal.assert_no_alert_numbers(
            "## Alert proposals: publish\n\n- sandbox verdicts dropped: {0} "
            "({1}); their classes have no verdict and are not "
            "proposed\n".format(len(dropped), "; ".join(dropped))), env)
    # A refused (tampered) proposal fails the job visibly as well.
    refused = any(d.startswith("a proposal was refused") for d in dropped)
    return 1 if refused or any(o["outcome"] == "publish-failed"
                               for o in outcomes) else 0


if __name__ == "__main__":
    sys.exit(main())

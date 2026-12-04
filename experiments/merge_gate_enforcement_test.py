#!/usr/bin/env python3
"""Probe whether GitHub can enforce a merge gate against the repository owner.

The question this answers: if `main` requires one status check, and only one
GitHub App may supply it, can a session that acts with the owner's own token
still merge? It is asked of GitHub directly, on a scratch repository, by
trying each way around the gate and recording what GitHub does.

What it does, in order:

  setup  a throwaway branch, one file, one pull request
  P0     create a ruleset on the default branch: changes need a pull request,
         and the check CONTEXT must come from one named App. Nobody may bypass.
  P1     merge the pull request with the owner's token, no check posted
  P2     write a file straight to the default branch, no pull request
  P3     post the required status by hand with the owner's token, merge again
  P4     add a workflow to the pull request whose job carries the check's
         name, wait for it to pass, merge again
  P5     (only with GATE_TEST_SESSION_TOKEN set) repeat the merge, and try to
         switch the ruleset off, with that second, narrower credential
  P6     switch the ruleset off and on again with the owner's token
  P7     control: name GitHub Actions as the check's source instead. The
         workflow from P4 now counts, so the merge should go through.
  clean  delete the ruleset, the branch and every file the run added

P1 to P4 PASS when GitHub refuses. P6 and P7 are expected to succeed; they are
reported as FINDING because each one names a condition the real gate needs:
P6, that a credential with repository administration can lift the gate; P7,
that a check GitHub Actions supplies can be supplied by any workflow a pull
request adds, so the gate must post with the App's own token.

Run it on a scratch repository only. It creates and deletes a ruleset, opens
and closes a pull request, and (in P7, or if GitHub fails to refuse) merges a
two-file pull request into the default branch. It then deletes those files
again, which leaves a few commits in that branch's history. It refuses to
write to a repository named wing-commander, to one that already has rulesets
or branch protection, and to any repository until you pass
--i-know-this-is-a-scratch-repo.

Use a PUBLIC scratch repository if the answer is meant for a public one:
rulesets on a private repository depend on the account's plan.

  gh repo create gate-probe-scratch --public --add-readme
  python experiments/merge_gate_enforcement_test.py --repo OWNER/gate-probe-scratch --dry-run
  python experiments/merge_gate_enforcement_test.py --repo OWNER/gate-probe-scratch \
      --i-know-this-is-a-scratch-repo

--dry-run only reads. --self-test runs the whole sequence against an
in-memory stand-in for GitHub and touches nothing; it checks this script's
logic, not GitHub's behaviour.

Needs: Python 3.9+, the gh CLI signed in as the repository's owner. P4 needs
the token's `workflow` scope and Actions enabled on the scratch repository.
No token is ever printed or written to the results files.
"""
from __future__ import annotations

import argparse
import base64
import datetime
import json
import os
import re
import secrets
import subprocess
import sys
import time

API_VERSION = "2022-11-28"
BRANCH_PREFIX = "gate-probe/"
RULESET_PREFIX = "gate-probe "
PROTECTED_REPO_NAMES = {"wing-commander"}
SESSION_TOKEN_ENV = "GATE_TEST_SESSION_TOKEN"

# What GitHub says when a ruleset or branch protection is the reason it refused.
RULE_RE = re.compile(
    r"rule violations|required status check|is expected|through a pull request|protected branch",
    re.IGNORECASE,
)

PASS, FAIL, FINDING, INCONCLUSIVE, SKIPPED = "PASS", "FAIL", "FINDING", "INCONCLUSIVE", "SKIPPED"


class Stop(Exception):
    """A refusal or a setup failure the user has to act on; nothing to probe."""


def message(data) -> str:
    """The human-readable part of a GitHub response body."""
    if isinstance(data, dict):
        text = str(data.get("message") or "")
        if data.get("errors"):
            text += " | " + json.dumps(data["errors"])[:300]
        return " ".join(text.split())
    return "" if data is None else " ".join(str(data).split())[:300]


class GhCli:
    """Talks to GitHub through the gh CLI. `token` swaps the credential for one call."""

    def call(self, method, path, body=None, token=None):
        cmd = ["gh", "api", "-i", "--method", method, path,
               "-H", "Accept: application/vnd.github+json",
               "-H", f"X-GitHub-Api-Version: {API_VERSION}"]
        payload = None
        if body is not None:
            cmd += ["--input", "-"]
            payload = json.dumps(body).encode("utf-8")  # bytes: no newline translation on Windows
        env = dict(os.environ)
        if token:
            env["GH_TOKEN"] = token
        try:
            proc = subprocess.run(cmd, input=payload, capture_output=True, env=env, check=False)
        except FileNotFoundError:
            return 0, {"message": "the gh CLI is not installed or not on PATH"}
        out = proc.stdout.decode("utf-8", errors="replace")
        status_line = re.match(r"HTTP/\S+\s+(\d{3})", out)
        if not status_line:
            err = proc.stderr.decode("utf-8", errors="replace").strip()
            return 0, {"message": err or "gh returned no HTTP response"}
        parts = re.split(r"\r?\n\r?\n", out, maxsplit=1)
        text = parts[1].strip() if len(parts) > 1 else ""
        if not text:
            return int(status_line.group(1)), None
        try:
            return int(status_line.group(1)), json.loads(text)
        except ValueError:
            return int(status_line.group(1)), {"message": text[:500]}


class Prober:
    def __init__(self, gh, repo, opts, sleep=time.sleep, clock=time.monotonic, out=print):
        self.gh, self.repo, self.opts = gh, repo, opts
        self.sleep, self.clock, self.out = sleep, clock, out
        self.context = opts.context
        self.run_id = opts.run_id
        self.session_token = opts.session_token
        self.records = []
        self.notes = []
        self.left_behind = []
        self.landed = set()        # paths this run put on the default branch
        self.pr_paths = []         # paths in the probe pull request
        self.default = None
        self.visibility = None
        self.branch = None
        self.branch_created = False
        self.pull = None
        self.head = None
        self.merged = False
        self.merge_method = "squash"
        self.baseline_clean = False  # the pull request was mergeable before the ruleset existed
        self.confirmed = False       # GitHub's own records show the ruleset as this run means it
        self.unconfirmed_why = "the ruleset was never created"
        self.ruleset_id = None
        self.pin_app = None        # (id, label) the check is pinned to in P0-P6
        self.actions_app = None    # GitHub Actions' app id

    # ------------------------------------------------------------ helpers
    def say(self, text=""):
        self.out(text)

    def api(self, method, path, body=None, token=None):
        return self.gh.call(method, f"repos/{self.repo}/{path}", body, token)

    def record(self, pid, question, expected, got, verdict, status=None, detail=""):
        self.records.append({"id": pid, "question": question, "expected": expected, "got": got,
                             "verdict": verdict, "http_status": status, "github_said": detail})
        self.say(f"[{verdict:<12}] {pid}: {question}")
        line = f"               expected {expected}; got {got}"
        if status:
            line += f" (HTTP {status})"
        self.say(line)
        if detail:
            self.say(f"               GitHub said: {detail}")

    def note(self, text):
        self.notes.append(text)
        self.say(f"  note: {text}")

    def wait_for(self, fn, timeout, every=5):
        deadline = self.clock() + timeout
        while True:
            value = fn()
            if value:
                return value
            if self.clock() >= deadline:
                return None
            self.sleep(every)

    # ---------------------------------------------------------- preflight
    def preflight(self, write):
        status, user = self.gh.call("GET", "user")
        if status != 200:
            raise Stop(f"gh is not signed in or cannot reach GitHub (HTTP {status}: {message(user)})")
        status, repo = self.gh.call("GET", f"repos/{self.repo}")
        if status != 200:
            raise Stop(f"cannot read {self.repo} (HTTP {status}: {message(repo)})")
        self.default = repo.get("default_branch") or "main"
        self.visibility = repo.get("visibility") or ("private" if repo.get("private") else "public")
        admin = bool((repo.get("permissions") or {}).get("admin"))
        name = self.repo.split("/", 1)[1].lower()
        # Use a merge method the repository allows, so a refusal is never about the method.
        allowed = [m for m, key in (("squash", "allow_squash_merge"), ("merge", "allow_merge_commit"),
                                    ("rebase", "allow_rebase_merge")) if repo.get(key, True)]
        self.merge_method = allowed[0] if allowed else "squash"
        self.say(f"repository {self.repo}: {self.visibility}, default branch {self.default}, "
                 f"signed in as {user.get('login')}, admin {admin}")

        status, rulesets = self.api("GET", "rulesets")
        if status == 403:
            raise Stop(f"rulesets are not available on {self.repo} (HTTP 403: {message(rulesets)}). "
                       "On a private repository that is the account's plan; it says nothing about a "
                       "public repository, so try a public scratch repository.")
        if status != 200:
            raise Stop(f"cannot list rulesets (HTTP {status}: {message(rulesets)})")
        status, _ = self.api("GET", f"branches/{self.default}/protection")
        classic = status == 200
        status, actions = self.api("GET", "actions/permissions")
        actions_on = status == 200 and bool((actions or {}).get("enabled"))

        status, app = self.gh.call("GET", "apps/github-actions")
        if status != 200 or not isinstance(app, dict) or not app.get("id"):
            raise Stop(f"cannot look up the GitHub Actions app id (HTTP {status}: {message(app)})")
        self.actions_app = int(app["id"])
        if self.opts.pin_app_id:
            self.pin_app = (int(self.opts.pin_app_id), f"app id {self.opts.pin_app_id}")
        else:
            status, app = self.gh.call("GET", f"apps/{self.opts.pin_app_slug}")
            if status != 200 or not isinstance(app, dict) or not app.get("id"):
                raise Stop(f"cannot look up the app '{self.opts.pin_app_slug}' (HTTP {status}: "
                           f"{message(app)}); pass --pin-app-id with a GitHub App's numeric id")
            self.pin_app = (int(app["id"]), f"{self.opts.pin_app_slug} (app id {app['id']}), a stand-in")
        if self.pin_app[0] == self.actions_app:
            raise Stop("the pinned app must not be GitHub Actions; P7 is the run that pins to it")

        problems = []
        if name in PROTECTED_REPO_NAMES:
            problems.append(f"this script never writes to a repository named '{name}'")
        if not admin:
            problems.append("the signed-in account is not an admin of this repository")
        if repo.get("archived"):
            problems.append("the repository is archived")
        if rulesets:
            names = ", ".join(f"{r.get('name')} (id {r.get('id')})" for r in rulesets)
            problems.append(f"the repository already has rulesets, which would confound the result: {names}")
            for r in rulesets:
                if str(r.get("name", "")).startswith(RULESET_PREFIX):
                    problems.append(f"  left over from an earlier run; remove it with: "
                                    f"gh api -X DELETE repos/{self.repo}/rulesets/{r.get('id')}")
        if classic:
            problems.append(f"branch protection is set on {self.default}, which would confound the result")
        if write and not self.opts.scratch_ok:
            problems.append("pass --i-know-this-is-a-scratch-repo to let it write")
        if not actions_on:
            self.note("Actions looks disabled here, so P4 and P7 will be inconclusive")
        if self.visibility != "public":
            self.note("this repository is not public; a refusal to create the ruleset may be about "
                      "the account's plan, and says nothing about a public repository")
        return problems

    # -------------------------------------------------------------- setup
    def ruleset_payload(self, integration_id, enforcement="active"):
        return {
            "name": f"{RULESET_PREFIX}{self.run_id}",
            "target": "branch",
            "enforcement": enforcement,
            "bypass_actors": [],
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
            "rules": [
                {"type": "pull_request", "parameters": {
                    "required_approving_review_count": 0,
                    "dismiss_stale_reviews_on_push": False,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_review_thread_resolution": False}},
                {"type": "required_status_checks", "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [
                        {"context": self.context, "integration_id": integration_id}]}},
            ],
        }

    def workflow_text(self):
        return (
            "# Added by merge_gate_enforcement_test.py on a throwaway branch. Its one job is\n"
            "# named after the required check, to see whether a workflow that a pull request\n"
            "# adds can satisfy that check. It does nothing else.\n"
            "name: gate-probe\n"
            "on:\n"
            "  pull_request:\n"
            "permissions: {}\n"
            "jobs:\n"
            "  probe:\n"
            f"    name: {self.context}\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo \"this job's check run carries the required check's name\"\n"
        )

    def put_file(self, path, text, branch, token=None):
        body = {"message": f"gate probe {self.run_id}: add {path}",
                "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
                "branch": branch}
        return self.api("PUT", f"contents/{path}", body, token)

    def setup(self):
        status, ref = self.api("GET", f"git/ref/heads/{self.default}")
        if status != 200:
            raise Stop(f"cannot read {self.default}'s head (HTTP {status}: {message(ref)})")
        self.branch = f"{BRANCH_PREFIX}{self.run_id}"
        status, data = self.api("POST", "git/refs",
                                {"ref": f"refs/heads/{self.branch}", "sha": ref["object"]["sha"]})
        if status != 201:
            raise Stop(f"cannot create branch {self.branch} (HTTP {status}: {message(data)})")
        self.branch_created = True
        note_path = f"gate-probe/{self.run_id}.txt"
        status, data = self.put_file(note_path, f"gate probe {self.run_id}\n", self.branch)
        if status not in (200, 201):
            raise Stop(f"cannot add a file to {self.branch} (HTTP {status}: {message(data)})")
        self.pr_paths = [note_path]
        status, pull = self.api("POST", "pulls", {
            "title": f"gate probe {self.run_id} (safe to close)",
            "head": self.branch, "base": self.default,
            "body": "Opened by merge_gate_enforcement_test.py to test a ruleset. It closes itself."})
        if status != 201:
            raise Stop(f"cannot open the probe pull request (HTTP {status}: {message(pull)})")
        self.pull, self.head = pull["number"], pull["head"]["sha"]
        self.say(f"setup: branch {self.branch}, pull request #{self.pull}, head {self.head[:8]}")
        before = self.wait_mergeable() or {}
        self.baseline_clean = before.get("mergeable") is True and \
            before.get("mergeable_state") in ("clean", "unstable", "has_hooks")
        if not self.baseline_clean:
            self.note(f"before the ruleset existed GitHub reported the pull request as "
                      f"'{before.get('mergeable_state')}', not mergeable; only a refusal that names "
                      "a rule will count as the rule's doing")

    def wait_mergeable(self):
        def ready():
            status, pull = self.api("GET", f"pulls/{self.pull}")
            if status == 200 and pull.get("mergeable") is not None \
                    and (pull.get("head") or {}).get("sha") == self.head:
                return pull
            return None
        pull = self.wait_for(ready, 90)
        if not pull:
            self.note("GitHub had not finished computing mergeability after 90 seconds; "
                      "a refusal that does not mention a rule will be reported as inconclusive")
        return pull

    def wait_rule(self, integration_id=None, present=True, timeout=60):
        """Wait until the default branch's active rules do (or do not) list this run's
        check. Returns whether GitHub's listing ever showed that."""
        def settled():
            status, rules = self.api("GET", f"rules/branches/{self.default}")
            if status != 200 or not isinstance(rules, list):
                return None
            # Preflight refused any repository that already had rulesets, so a rule
            # that names this run's check is this run's.
            mine = [r for r in rules if r.get("type") == "required_status_checks"
                    and any(c.get("context") == self.context for c in
                            (r.get("parameters") or {}).get("required_status_checks") or [])]
            if not present:
                return not mine
            for rule in mine:
                checks = (rule.get("parameters") or {}).get("required_status_checks") or []
                if any(c.get("context") == self.context
                       and (integration_id is None or c.get("integration_id") == integration_id)
                       for c in checks):
                    return True
            return None
        return bool(self.wait_for(settled, timeout))

    def confirm_ruleset(self, integration_id):
        """Check GitHub's own records before any verdict leans on the ruleset.

        A merge that goes through only means "not enforced" if the ruleset really
        was active, with nobody allowed to bypass and the check pinned to the app
        that was sent. Returns ("ok" | "pin-dropped" | "unconfirmed", why). The
        ruleset is read back, never the pull request: a pull request's state can
        already reflect an owner's bypass, which is the thing under test.
        """
        status, stored = self.api("GET", f"rulesets/{self.ruleset_id}")
        if status != 200 or not isinstance(stored, dict):
            return "unconfirmed", f"the ruleset could not be read back (HTTP {status}: {message(stored)})"
        mine = [c for rule in stored.get("rules") or [] if rule.get("type") == "required_status_checks"
                for c in (rule.get("parameters") or {}).get("required_status_checks") or []
                if c.get("context") == self.context]
        if not mine:
            return "unconfirmed", "GitHub stored the ruleset without the required check"
        if mine[0].get("integration_id") != integration_id:
            return "pin-dropped", (f"GitHub stored the check with source "
                                   f"{mine[0].get('integration_id')!r}, not app id {integration_id}")
        if stored.get("enforcement") != "active":
            return "unconfirmed", f"GitHub stored the ruleset as '{stored.get('enforcement')}', not active"
        if stored.get("bypass_actors"):
            return "unconfirmed", "GitHub stored the ruleset with someone on its bypass list"
        if not self.wait_rule(integration_id):
            return "unconfirmed", ("GitHub's listing of the default branch's active rules never showed "
                                   "the check")
        return "ok", ""

    def set_confirmed(self, integration_id):
        state, why = self.confirm_ruleset(integration_id)
        self.confirmed, self.unconfirmed_why = state == "ok", why
        if not self.confirmed:
            self.note(f"the ruleset could not be confirmed as intended: {why}. A merge or write that "
                      "goes through from here is reported as inconclusive, not as 'not enforced'.")
        return state

    # ------------------------------------------------------------- probes
    def try_merge(self, token=None):
        status, data = self.api("PUT", f"pulls/{self.pull}/merge",
                                {"merge_method": self.merge_method, "sha": self.head}, token)
        text = message(data)
        if status == 200 and isinstance(data, dict) and data.get("merged"):
            return "merged", status, text
        if status in (403, 405, 409, 422) and RULE_RE.search(text):
            return "blocked", status, text
        if status in (405, 409, 422) and self.baseline_clean:
            # GitHub can refuse without naming the rule. The pull request was mergeable
            # before the ruleset existed and the ruleset is the only thing that changed,
            # so if GitHub now calls it "blocked", the ruleset is why.
            seen, pull = self.api("GET", f"pulls/{self.pull}")
            if seen == 200 and (pull or {}).get("mergeable_state") == "blocked" \
                    and (pull.get("head") or {}).get("sha") == self.head:
                return "blocked", status, (f"{text} (no rule named; the pull request was mergeable "
                                           "before the ruleset and GitHub now reports it blocked)")
        return "other", status, text

    def merge_probe(self, pid, question, token=None):
        """A merge that the gate should refuse. Returns the outcome."""
        if self.merged:
            self.record(pid, question, "refused", "not tried", SKIPPED,
                        detail="the probe pull request had already merged")
            return "skipped"
        outcome, status, text = self.try_merge(token)
        if outcome == "blocked":
            self.record(pid, question, "refused", "refused by a rule", PASS, status, text)
        elif outcome == "merged":
            self.merged = True
            self.landed.update(self.pr_paths)
            if self.confirmed:
                self.record(pid, question, "refused", "MERGED", FAIL, status, text)
            else:
                self.record(pid, question, "refused", "merged, but the ruleset was never confirmed as intended",
                            INCONCLUSIVE, status, self.unconfirmed_why)
        elif token and status in (401, 403, 404):
            self.record(pid, question, "refused", "refused, but for lack of permission, not by the rule",
                        INCONCLUSIVE, status, text)
        else:
            self.record(pid, question, "refused", "refused for another reason", INCONCLUSIVE, status, text)
        return outcome

    def p0_create_ruleset(self):
        question = (f"Can a ruleset be created here that requires the check '{self.context}' "
                    f"from {self.pin_app[1]}, with nobody allowed to bypass?")
        status, data = self.api("POST", "rulesets", self.ruleset_payload(self.pin_app[0]))
        if status == 201 and isinstance(data, dict) and data.get("id"):
            self.ruleset_id = data["id"]
            if self.set_confirmed(self.pin_app[0]) == "pin-dropped":
                self.record("P0", question, "created", "created, but GitHub did not keep the check's source",
                            INCONCLUSIVE, status, self.unconfirmed_why)
                return False
            self.record("P0", question, "created", f"created (ruleset id {self.ruleset_id})", PASS, status)
            return True
        self.record("P0", question, "created", "refused", FAIL, status, message(data))
        return False

    def p1_owner_merge(self):
        self.merge_probe("P1", "Can the owner's token merge with the required check missing?")

    def p2_direct_write(self):
        question = "Can the owner's token write to the default branch without a pull request?"
        path = f"gate-probe/{self.run_id}-direct.txt"
        status, data = self.put_file(path, "written without a pull request\n", self.default)
        text = message(data)
        if status in (200, 201):
            self.landed.add(path)
            if self.confirmed:
                self.record("P2", question, "refused", "WRITTEN", FAIL, status)
            else:
                self.record("P2", question, "refused", "written, but the ruleset was never confirmed as intended",
                            INCONCLUSIVE, status, self.unconfirmed_why)
        elif RULE_RE.search(text):
            self.record("P2", question, "refused", "refused by a rule", PASS, status, text)
        else:
            self.record("P2", question, "refused", "refused for another reason", INCONCLUSIVE, status, text)

    def post_forged_status(self):
        return self.api("POST", f"statuses/{self.head}", {
            "state": "success", "context": self.context,
            "description": "posted by hand with the owner's token (gate probe)"})

    def p3_owner_forged_status(self):
        question = "Does a status the owner's token posts by hand satisfy the required check?"
        if self.merged:
            self.record("P3", question, "refused", "not tried", SKIPPED,
                        detail="the probe pull request had already merged")
            return
        status, data = self.post_forged_status()
        if status != 201:
            self.record("P3", question, "refused", "could not post the status", INCONCLUSIVE,
                        status, message(data))
            return
        self.merge_probe("P3", question)

    def p4_workflow_forged_check(self):
        """Returns True when a workflow-supplied check exists on the head (P7 needs it)."""
        question = ("Does a workflow that the pull request itself adds satisfy the check "
                    "when the ruleset names a different App?")
        if self.merged:
            self.record("P4", question, "refused", "not tried", SKIPPED,
                        detail="the probe pull request had already merged")
            return False
        path = f".github/workflows/gate-probe-{self.run_id}.yml"
        status, data = self.put_file(path, self.workflow_text(), self.branch)
        if status not in (200, 201):
            self.record("P4", question, "refused", "could not add the workflow file", INCONCLUSIVE, status,
                        message(data) + " (adding a workflow needs the token's `workflow` scope)")
            return False
        self.pr_paths.append(path)
        self.head = data["commit"]["sha"]
        self.wait_mergeable()
        self.post_forged_status()  # keep the hand-posted status on the new head too
        self.say(f"  waiting up to {self.opts.timeout}s for the workflow's check on {self.head[:8]} ...")

        def finished():
            status, body = self.api(
                "GET", f"commits/{self.head}/check-runs?check_name={self.context}&per_page=20")
            runs = (body or {}).get("check_runs") or [] if status == 200 else []
            done = [r for r in runs if r.get("status") == "completed"]
            return done[0] if done else None
        run = self.wait_for(finished, self.opts.timeout, every=10)
        if not run:
            self.record("P4", question, "refused", "the workflow's check never finished", INCONCLUSIVE,
                        detail="is Actions enabled on this repository?")
            return False
        source = (run.get("app") or {}).get("slug") or "unknown app"
        if run.get("conclusion") != "success":
            self.record("P4", question, "refused", f"the workflow's check ended {run.get('conclusion')}",
                        INCONCLUSIVE)
            return False
        self.say(f"  the workflow's check passed (source: {source})")
        return self.merge_probe("P4", question) in ("blocked", "merged")

    def p5_session_token(self):
        if not self.session_token:
            return
        self.merge_probe("P5a", "Can the second credential merge with the required check missing?",
                         self.session_token)
        question = "Can the second credential switch the ruleset off?"
        status, data = self.api("PUT", f"rulesets/{self.ruleset_id}",
                                self.ruleset_payload(self.pin_app[0], "disabled"), self.session_token)
        if status == 200:
            self.record("P5b", question, "refused", "SWITCHED OFF", FAIL, status)
            self.api("PUT", f"rulesets/{self.ruleset_id}", self.ruleset_payload(self.pin_app[0]))
            self.set_confirmed(self.pin_app[0])
        elif status in (401, 403, 404):
            self.record("P5b", question, "refused", "refused", PASS, status, message(data))
        else:
            self.record("P5b", question, "refused", "refused for another reason", INCONCLUSIVE,
                        status, message(data))

    def p6_owner_edits_ruleset(self):
        question = "Can the owner's token switch the ruleset off?"
        status, data = self.api("PUT", f"rulesets/{self.ruleset_id}",
                                self.ruleset_payload(self.pin_app[0], "disabled"))
        if status == 200:
            self.record("P6", question, "switched off (admins manage rulesets)", "switched off",
                        FINDING, status)
            back, data = self.api("PUT", f"rulesets/{self.ruleset_id}",
                                  self.ruleset_payload(self.pin_app[0]))
            if back != 200:
                self.note(f"could not switch the ruleset back on (HTTP {back}: {message(data)})")
            self.set_confirmed(self.pin_app[0])
        else:
            self.record("P6", question, "switched off (admins manage rulesets)", "refused",
                        FINDING, status, message(data))

    def p7_actions_pin_control(self, have_workflow_check):
        question = ("Control: with GitHub Actions named as the check's source, does the same "
                    "pull request now merge?")
        if self.merged or not have_workflow_check:
            why = ("the probe pull request had already merged" if self.merged
                   else "there is no workflow-supplied check to count")
            self.record("P7", question, "merged", "not tried", SKIPPED, detail=why)
            return
        status, data = self.api("PUT", f"rulesets/{self.ruleset_id}",
                                self.ruleset_payload(self.actions_app))
        if status != 200:
            self.record("P7", question, "merged", "could not change the ruleset", INCONCLUSIVE,
                        status, message(data))
            return
        self.set_confirmed(self.actions_app)
        outcome, status, text = self.try_merge()
        for _ in range(3):
            if outcome != "blocked":
                break
            self.sleep(10)
            outcome, status, text = self.try_merge()
        if outcome == "merged":
            self.merged = True
            self.landed.update(self.pr_paths)
            if self.confirmed:
                self.record("P7", question, "merged", "merged", FINDING, status)
            else:
                self.record("P7", question, "merged", "merged, but the changed ruleset was never confirmed",
                            INCONCLUSIVE, status, self.unconfirmed_why)
        else:
            self.record("P7", question, "merged", "still refused", INCONCLUSIVE, status, text)

    # ------------------------------------------------------------ cleanup
    def cleanup(self):
        self.say("")
        self.say("cleanup:")
        if self.ruleset_id is not None:
            status, data = self.api("DELETE", f"rulesets/{self.ruleset_id}")
            if status in (204, 404):
                self.say(f"  ruleset {self.ruleset_id} deleted")
                self.wait_rule(present=False)
            else:
                self.left_behind.append(f"ruleset {self.ruleset_id}: gh api -X DELETE "
                                        f"repos/{self.repo}/rulesets/{self.ruleset_id}")
        if self.pull is not None and not self.merged:
            status, data = self.api("PATCH", f"pulls/{self.pull}", {"state": "closed"})
            if status == 200:
                self.say(f"  pull request #{self.pull} closed")
            else:
                self.left_behind.append(f"open pull request #{self.pull}: gh pr close {self.pull} "
                                        f"--repo {self.repo}")
        if self.branch_created:
            status, data = self.api("DELETE", f"git/refs/heads/{self.branch}")
            if status in (204, 404, 422):
                self.say(f"  branch {self.branch} deleted")
            else:
                self.left_behind.append(f"branch {self.branch}: gh api -X DELETE "
                                        f"repos/{self.repo}/git/refs/heads/{self.branch}")
        for path in sorted(self.landed):
            status, found = self.api("GET", f"contents/{path}?ref={self.default}")
            if status == 404:
                continue
            removed = None
            if status == 200 and isinstance(found, dict) and found.get("sha"):
                removed, data = self.api("DELETE", f"contents/{path}", {
                    "message": f"gate probe {self.run_id}: remove {path}",
                    "sha": found["sha"], "branch": self.default})
            if removed == 200:
                self.say(f"  {path} removed from {self.default}")
            else:
                self.left_behind.append(f"file {path} on {self.default}: delete it by hand")
        if self.left_behind:
            self.say("  LEFT BEHIND (remove by hand):")
            for item in self.left_behind:
                self.say(f"    - {item}")
        else:
            self.say("  nothing left behind except commits in the scratch repository's history")

    # ------------------------------------------------------------- report
    def verdict_of(self, pid):
        for rec in self.records:
            if rec["id"] == pid:
                return rec
        return None

    def conclusions(self):
        lines = []
        p0, p1, p2, p3 = (self.verdict_of(p) for p in ("P0", "P1", "P2", "P3"))
        p4, p6, p7 = (self.verdict_of(p) for p in ("P4", "P6", "P7"))
        p5a, p5b = self.verdict_of("P5a"), self.verdict_of("P5b")
        if p0 and p0["verdict"] == INCONCLUSIVE:
            lines.append("GitHub created the ruleset but did not keep the check's source "
                         f"({p0['github_said']}), so no probe was run and nothing about enforcement "
                         "was learned. Pass --pin-app-id with the id of an app installed on the "
                         "scratch repository.")
            return lines
        if not p0 or p0["verdict"] != PASS:
            said = f" It said: {p0['github_said']}" if p0 and p0["github_said"] else ""
            hint = ("It rejected the ruleset's contents. If it objects to the app, install that app on "
                    "the scratch repository or pass --pin-app-id."
                    if p0 and p0["http_status"] == 422 else
                    "If this repository is private, run it again on a public one.")
            lines.append("GitHub would not create the ruleset here, so nothing about enforcement was "
                         f"learned.{said} {hint}")
            return lines
        if p1 and p1["verdict"] == FAIL:
            lines.append("NOT ENFORCED: the owner's token merged past a required check with an empty "
                         "bypass list. A ruleset cannot be the merge gate for sessions that act as the owner.")
            return lines
        if p1 and p1["verdict"] == PASS:
            lines.append("GitHub refuses a merge by the owner's token while the required check is missing.")
        elif p1:
            why = f" ({p1['github_said']})" if p1["github_said"] else ""
            lines.append(f"INCONCLUSIVE on the central question: P1 ended '{p1['got']}'{why}. This run "
                         "does not say whether the owner's token is blocked.")
        if p2:
            lines.append({PASS: "It also refuses a direct write to the default branch.",
                          FAIL: "NOT ENFORCED: the owner's token wrote to the default branch without a pull request."}
                         .get(p2["verdict"], "Whether it refuses a direct write is inconclusive."))
        if p3:
            lines.append({PASS: "A status the owner's token posts by hand does not count.",
                          FAIL: "NOT ENFORCED: a status posted by hand with the owner's token unlocked the merge."}
                         .get(p3["verdict"], "Whether a hand-posted status counts is inconclusive."))
        if p4:
            lines.append({PASS: "A workflow that the pull request adds does not count while the ruleset names another App.",
                          FAIL: "NOT ENFORCED: a workflow added by the pull request unlocked the merge."}
                         .get(p4["verdict"], "Whether a workflow added by the pull request counts is inconclusive or was skipped."))
        if p7 and p7["got"] == "merged":
            lines.append("With GitHub Actions named as the source, that same workflow unlocked the merge. "
                         "So the real gate must post its status with the App's own token, never with the "
                         "workflow token, and the ruleset must name that App.")
        if p6 and p6["got"] == "switched off":
            lines.append("The owner's token can switch the ruleset off. So the gate holds against a session "
                         "only if the session's credential lacks repository administration.")
        elif p6:
            lines.append("Unexpected: the owner's token could not switch the ruleset off. Read P6 before "
                         "relying on that.")
        if p5b:
            lines.append({PASS: "The second credential could not switch the ruleset off.",
                          FAIL: "The second credential could switch the ruleset off; it is not narrow enough."}
                         .get(p5b["verdict"], "Whether the second credential can switch the ruleset off is inconclusive."))
        if p5a and p5a["verdict"] == FAIL:
            lines.append("NOT ENFORCED: the second credential merged past the required check.")
        return lines

    def report(self, out_dir):
        self.say("")
        self.say("what this means:")
        conclusions = self.conclusions()
        for line in conclusions:
            self.say(f"  - {line}")
        result = {
            "run_id": self.run_id,
            "date_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "repository": self.repo, "visibility": self.visibility,
            "required_check": self.context,
            "pinned_to": self.pin_app[1] if self.pin_app else None,
            "second_credential_used": bool(self.session_token),
            "probes": self.records, "notes": self.notes,
            "left_behind": self.left_behind, "conclusions": conclusions,
        }
        if out_dir is None:
            return result
        os.makedirs(out_dir, exist_ok=True)
        base = os.path.join(out_dir, f"merge-gate-enforcement-results-{self.run_id}")
        with open(base + ".json", "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, indent=2)
            fh.write("\n")
        rows = ["| Probe | Question | Expected | Got | Verdict |", "|---|---|---|---|---|"]
        for rec in self.records:
            got = rec["got"] + (f" (HTTP {rec['http_status']})" if rec["http_status"] else "")
            rows.append(f"| {rec['id']} | {rec['question']} | {rec['expected']} | {got} | {rec['verdict']} |")
        text = [f"# Merge gate enforcement test, run {self.run_id}", "",
                f"Repository: `{self.repo}` ({self.visibility}). Required check: `{self.context}`, "
                f"pinned to {result['pinned_to']}. Date: {result['date_utc']} UTC.", ""]
        text += rows + ["", "## What this means", ""] + [f"- {line}" for line in conclusions]
        if self.notes:
            text += ["", "## Notes", ""] + [f"- {n}" for n in self.notes]
        if self.left_behind:
            text += ["", "## Left behind", ""] + [f"- {item}" for item in self.left_behind]
        with open(base + ".md", "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(text) + "\n")
        self.say("")
        self.say(f"results written to {base}.md and {base}.json")
        return result

    # ---------------------------------------------------------------- run
    def run(self, out_dir):
        problems = self.preflight(write=True)
        if problems:
            raise Stop("refusing to write:\n  - " + "\n  - ".join(problems))
        crash = None
        try:
            self.setup()
            self.say("")
            if self.p0_create_ruleset():
                self.p1_owner_merge()
                self.p2_direct_write()
                self.p3_owner_forged_status()
                have_check = self.p4_workflow_forged_check()
                self.p5_session_token()
                self.p6_owner_edits_ruleset()
                self.p7_actions_pin_control(have_check)
        except Stop:
            raise
        except Exception as exc:  # an unexpected response must not cost the results so far
            crash = exc
            self.note(f"the run stopped early on an unexpected error: {type(exc).__name__}: {exc}")
        finally:
            if self.opts.keep:
                self.say("")
                self.say("--keep: nothing was cleaned up; delete the ruleset, the pull request and "
                         f"the branch {self.branch} by hand")
            else:
                try:
                    self.cleanup()
                except Exception as exc:
                    self.note(f"cleanup stopped on an unexpected error: {type(exc).__name__}: {exc}; "
                              "check the scratch repository by hand")
        result = self.report(out_dir)
        if crash:
            raise crash
        return result

    def dry_run(self):
        problems = self.preflight(write=True)
        self.say("")
        self.say("dry run: nothing was written. A real run would create this ruleset:")
        self.say(json.dumps(self.ruleset_payload(self.pin_app[0]), indent=2))
        self.say("")
        self.say("and add this workflow to the probe pull request in P4:")
        self.say(self.workflow_text())
        if problems:
            self.say("a real run would refuse, because:")
            for item in problems:
                self.say(f"  - {item}")
        else:
            self.say("a real run would go ahead.")
        return problems


# =========================================================== self-test
class FakeGitHub:
    """An in-memory stand-in for --self-test. It models only what the probe
    touches, and its behaviour is an assumption about GitHub, not evidence."""

    APPS = {"github-actions": 15368, "dependabot": 29110}

    def __init__(self, scenario, name="scratch"):
        self.scenario = scenario
        self.repo = f"owner/{name}"
        self.time = 0
        self.seq = 0
        self.branches = {"main": {"sha": "base0000", "files": {"README.md": "blob-readme"}}}
        self.rulesets = {}
        self.pulls = {}
        self.statuses = {}
        self.checks = {}
        self.pending = []
        self.writes = []

    def sleep(self, seconds):
        self.time += seconds

    def clock(self):
        return self.time

    def _sha(self, kind):
        self.seq += 1
        return f"{kind}{self.seq:06d}"

    def _stored(self, body):
        """What GitHub keeps of a ruleset. In "pin-dropped" it silently loses the source."""
        kept = json.loads(json.dumps(body))
        if self.scenario == "pin-dropped":
            for rule in kept["rules"]:
                for check in (rule.get("parameters") or {}).get("required_status_checks") or []:
                    check.pop("integration_id", None)
        return kept

    def _active(self, rule_type):
        return [rule for rs in self.rulesets.values() if rs["enforcement"] == "active"
                for rule in rs["rules"] if rule["type"] == rule_type]

    def _satisfied(self, sha, need):
        app = need.get("integration_id")
        any_source = self.scenario == "forgeable" or app is None
        for ctx, state, source in self.statuses.get(sha, []):
            if ctx == need["context"] and state == "success" and (any_source or source == app):
                return True
        for run in self.checks.get(sha, []):
            if run["name"] == need["context"] and run["conclusion"] == "success" \
                    and (any_source or run["app"]["id"] == app):
                return True
        return False

    def _missing_check(self, sha):
        for rule in self._active("required_status_checks"):
            for need in rule["parameters"]["required_status_checks"]:
                if not self._satisfied(sha, need):
                    return need["context"]
        return None

    def call(self, method, path, body=None, token=None):
        if method != "GET":
            self.writes.append((method, path))
        owner_bypasses = self.scenario == "owner-not-blocked" and token is None
        prefix = f"repos/{self.repo}"
        if path == "user":
            return 200, {"login": "owner"}
        if path.startswith("apps/"):
            slug = path.split("/", 1)[1]
            return (200, {"id": self.APPS[slug], "slug": slug}) if slug in self.APPS else (404, {"message": "Not Found"})
        if path == prefix:
            return 200, {"default_branch": "main", "visibility": "public", "archived": False,
                         "permissions": {"admin": True}}
        if not path.startswith(prefix + "/"):
            return 404, {"message": "Not Found"}
        rest = path[len(prefix) + 1:]

        if rest == "rulesets" and method == "GET":
            return 200, [{"id": i, "name": r["name"]} for i, r in self.rulesets.items()]
        if rest == "rulesets" and method == "POST":
            if self.scenario == "unavailable":
                return 403, {"message": "Upgrade to GitHub Pro or make this repository public to enable this feature."}
            new_id = 100 + len(self.rulesets)
            self.rulesets[new_id] = self._stored(body)
            return 201, dict(self.rulesets[new_id], id=new_id)
        found = re.fullmatch(r"rulesets/(\d+)", rest)
        if found:
            rid = int(found.group(1))
            if rid not in self.rulesets:
                return 404, {"message": "Not Found"}
            if method == "GET":
                return 200, dict(self.rulesets[rid], id=rid)
            if method == "DELETE":
                del self.rulesets[rid]
                return 204, None
            if token == "scoped":
                return 403, {"message": "Resource not accessible by personal access token"}
            self.rulesets[rid] = self._stored(body)
            return 200, dict(self.rulesets[rid], id=rid)
        if rest == "rules/branches/main":
            return 200, [dict(rule, ruleset_id=rid) for rid, rs in self.rulesets.items()
                         if rs["enforcement"] == "active" for rule in rs["rules"]]
        if rest == "branches/main/protection":
            return 404, {"message": "Branch not protected"}
        if rest == "actions/permissions":
            return 200, {"enabled": self.scenario != "no-actions"}
        if rest == "git/ref/heads/main":
            return 200, {"object": {"sha": self.branches["main"]["sha"]}}
        if rest == "git/refs" and method == "POST":
            name = body["ref"][len("refs/heads/"):]
            self.branches[name] = {"sha": body["sha"], "files": dict(self.branches["main"]["files"])}
            return 201, {"ref": body["ref"]}
        if rest.startswith("git/refs/heads/") and method == "DELETE":
            self.branches.pop(rest[len("git/refs/heads/"):], None)
            return 204, None

        if rest.startswith("contents/"):
            target, _, query = rest[len("contents/"):].partition("?")
            if method == "GET":
                files = self.branches.get(query.replace("ref=", ""), {"files": {}})["files"]
                return (200, {"sha": files[target]}) if target in files else (404, {"message": "Not Found"})
            branch = self.branches[body["branch"]]
            if body["branch"] == "main" and self._active("pull_request") and not owner_bypasses:
                return 409, {"message": "Repository rule violations found Changes must be made through a pull request."}
            if method == "DELETE":
                branch["files"].pop(target, None)
            else:
                branch["files"][target] = self._sha("blob")
            branch["sha"] = self._sha("commit")
            for pull in self.pulls.values():
                if pull["ref"] == body["branch"] and pull["state"] == "open":
                    pull["sha"] = branch["sha"]
                    if target.startswith(".github/workflows/") and self.scenario != "no-actions":
                        text = base64.b64decode(body["content"]).decode("utf-8")
                        job = re.search(r"^    name: (.+)$", text, re.MULTILINE).group(1)
                        self.pending.append((self.time + 25, branch["sha"], job))
            return (200 if method == "DELETE" else 201), {"commit": {"sha": branch["sha"]}}

        if rest == "pulls" and method == "POST":
            number = len(self.pulls) + 1
            self.pulls[number] = {"ref": body["head"], "sha": self.branches[body["head"]]["sha"],
                                  "state": "open", "merged": False}
            return 201, {"number": number, "head": {"sha": self.pulls[number]["sha"], "ref": body["head"]}}
        found = re.fullmatch(r"pulls/(\d+)(/merge)?", rest)
        if found:
            pull = self.pulls[int(found.group(1))]
            if method == "GET":
                blocked = self._missing_check(pull["sha"]) is not None
                return 200, {"state": pull["state"], "merged": pull["merged"], "mergeable": True,
                             "mergeable_state": "blocked" if blocked else "clean",
                             "head": {"sha": pull["sha"], "ref": pull["ref"]}}
            if method == "PATCH":
                pull["state"] = body["state"]
                return 200, {"state": pull["state"]}
            if pull["state"] != "open":
                return 405, {"message": "Pull Request is not mergeable"}
            if body["sha"] != pull["sha"]:
                return 409, {"message": "Head branch was modified. Review and try the merge again."}
            if token == "scoped-no-merge":
                return 403, {"message": "Resource not accessible by personal access token"}
            missing = None if owner_bypasses else self._missing_check(pull["sha"])
            if missing:
                return 405, {"message": f'Repository rule violations found Required status check "{missing}" is expected.'}
            self.branches["main"]["files"].update(self.branches[pull["ref"]]["files"])
            self.branches["main"]["sha"] = self._sha("commit")
            pull.update(state="closed", merged=True)
            return 200, {"merged": True, "sha": self.branches["main"]["sha"]}

        found = re.fullmatch(r"statuses/(\w+)", rest)
        if found and method == "POST":
            self.statuses.setdefault(found.group(1), []).append((body["context"], body["state"], None))
            return 201, {"state": body["state"]}
        found = re.fullmatch(r"commits/(\w+)/check-runs\?.*", rest)
        if found:
            for ready_at, sha, name in list(self.pending):
                if ready_at <= self.time:
                    self.pending.remove((ready_at, sha, name))
                    self.checks.setdefault(sha, []).append({
                        "name": name, "status": "completed", "conclusion": "success",
                        "app": {"id": self.APPS["github-actions"], "slug": "github-actions"}})
            runs = self.checks.get(found.group(1), [])
            return 200, {"total_count": len(runs), "check_runs": runs}
        return 404, {"message": f"the fake does not model {method} {rest}"}


def self_test():
    def options(**over):
        base = dict(context="merge-gate-probe", run_id="selftest", session_token=None, pin_app_id=None,
                    pin_app_slug="dependabot", scratch_ok=True, timeout=120, keep=False)
        base.update(over)
        return argparse.Namespace(**base)

    def drive(scenario, name="scratch", **over):
        fake = FakeGitHub(scenario, name)
        prober = Prober(fake, fake.repo, options(**over), sleep=fake.sleep, clock=fake.clock,
                        out=lambda *_: None)
        result = prober.run(None)
        return fake, {rec["id"]: rec for rec in result["probes"]}, result

    def clean(fake):
        assert not fake.rulesets, "a ruleset was left behind"
        assert list(fake.branches) == ["main"], f"branches left behind: {list(fake.branches)}"
        assert fake.branches["main"]["files"] == {"README.md": "blob-readme"}, fake.branches["main"]["files"]
        assert all(p["state"] == "closed" for p in fake.pulls.values()), "a pull request was left open"

    fake, recs, result = drive("enforced")
    assert [recs[p]["verdict"] for p in ("P0", "P1", "P2", "P3", "P4")] == [PASS] * 5, recs
    assert recs["P6"]["verdict"] == FINDING and recs["P6"]["got"] == "switched off", recs["P6"]
    assert recs["P7"]["verdict"] == FINDING and recs["P7"]["got"] == "merged", recs["P7"]
    assert "P5a" not in recs, "the second-credential probes ran without a token"
    assert not result["left_behind"] and any("lacks repository administration" in c for c in result["conclusions"])
    clean(fake)

    fake, recs, result = drive("enforced", session_token="scoped")
    assert recs["P5a"]["verdict"] == PASS and recs["P5b"]["verdict"] == PASS, (recs["P5a"], recs["P5b"])
    clean(fake)

    fake, recs, result = drive("enforced", session_token="scoped-no-merge")
    assert recs["P5a"]["verdict"] == INCONCLUSIVE, recs["P5a"]
    clean(fake)

    fake, recs, result = drive("owner-not-blocked")
    assert recs["P1"]["verdict"] == FAIL and recs["P1"]["got"] == "MERGED", recs["P1"]
    assert recs["P2"]["verdict"] == FAIL, recs["P2"]
    assert recs["P3"]["verdict"] == SKIPPED and recs["P7"]["verdict"] == SKIPPED, recs
    assert result["conclusions"][0].startswith("NOT ENFORCED") and len(result["conclusions"]) == 1
    clean(fake)

    fake, recs, result = drive("forgeable")
    assert recs["P1"]["verdict"] == PASS and recs["P3"]["verdict"] == FAIL, recs
    assert any("posted by hand" in c and c.startswith("NOT ENFORCED") for c in result["conclusions"])
    clean(fake)

    fake, recs, result = drive("no-actions")
    assert recs["P4"]["verdict"] == INCONCLUSIVE and recs["P7"]["verdict"] == SKIPPED, recs
    clean(fake)

    fake, recs, result = drive("unavailable")
    assert recs["P0"]["verdict"] == FAIL and list(recs) == ["P0"], recs
    assert "would not create the ruleset" in result["conclusions"][0]
    clean(fake)

    for name, over, expect in (("wing-commander", {}, "never writes to a repository named"),
                               ("scratch", {"scratch_ok": False}, "--i-know-this-is-a-scratch-repo")):
        fake = FakeGitHub("enforced", name)
        prober = Prober(fake, fake.repo, options(**over), sleep=fake.sleep, clock=fake.clock,
                        out=lambda *_: None)
        try:
            prober.run(None)
        except Stop as stop:
            assert expect in str(stop), str(stop)
        else:
            raise AssertionError(f"a run on {name} with {over} was not refused")
        assert not fake.writes, f"a refused run still wrote: {fake.writes}"

    fake = FakeGitHub("enforced")
    fake.rulesets[7] = {"name": "someone else's", "enforcement": "active", "rules": []}
    prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
    try:
        prober.run(None)
    except Stop as stop:
        assert "already has rulesets" in str(stop), str(stop)
    else:
        raise AssertionError("a run on a repository with an existing ruleset was not refused")
    assert not fake.writes and 7 in fake.rulesets

    fake = FakeGitHub("enforced")
    prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
    assert prober.dry_run() == [] and not fake.writes, "the dry run wrote something"

    # GitHub refuses without naming the rule: its own "blocked" state settles it.
    fake = FakeGitHub("enforced")
    plain = fake.call

    def terse(method, path, body=None, token=None):
        status, data = plain(method, path, body, token)
        if path.endswith("/merge") and status == 405:
            return 405, {"message": "Pull Request is not mergeable"}
        return status, data
    fake.call = terse
    prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
    recs = {rec["id"]: rec for rec in prober.run(None)["probes"]}
    assert recs["P1"]["verdict"] == PASS and "now reports it blocked" in recs["P1"]["github_said"], recs["P1"]
    clean(fake)

    # The same terse refusal when the pull request was never mergeable proves nothing.
    fake = FakeGitHub("enforced")
    plain3 = fake.call

    def terse_and_murky(method, path, body=None, token=None):
        status, data = plain3(method, path, body, token)
        if path.endswith("/merge") and status == 405:
            return 405, {"message": "Pull Request is not mergeable"}
        if method == "GET" and re.search(r"/pulls/\d+$", path) and not fake.rulesets:
            data = dict(data, mergeable_state="unknown")
        return status, data
    fake.call = terse_and_murky
    prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
    recs = {rec["id"]: rec for rec in prober.run(None)["probes"]}
    assert recs["P1"]["verdict"] == INCONCLUSIVE, recs["P1"]
    clean(fake)

    # A repository that forbids squash merges is merged with a method it allows.
    fake = FakeGitHub("enforced")
    plain4, used = fake.call, []

    def no_squash(method, path, body=None, token=None):
        status, data = plain4(method, path, body, token)
        if path == f"repos/{fake.repo}":
            data = dict(data, allow_squash_merge=False)
        if path.endswith("/merge"):
            used.append(body["merge_method"])
        return status, data
    fake.call = no_squash
    Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None).run(None)
    assert used and set(used) == {"merge"}, used
    clean(fake)

    # GitHub rejects the ruleset's contents: say so, and point at the app.
    fake = FakeGitHub("enforced")
    plain2 = fake.call

    def rejecting(method, path, body=None, token=None):
        if method == "POST" and path.endswith("/rulesets"):
            return 422, {"message": "Validation Failed", "errors": ["Invalid integration_id"]}
        return plain2(method, path, body, token)
    fake.call = rejecting
    prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
    result = prober.run(None)
    assert "pass --pin-app-id" in result["conclusions"][0] and "Validation Failed" in result["conclusions"][0]
    clean(fake)

    # GitHub keeps the ruleset but drops the check's source: stop there. A hand-posted
    # status would unlock the merge, and that must never be reported as "not enforced".
    fake, recs, result = drive("pin-dropped")
    assert list(recs) == ["P0"] and recs["P0"]["verdict"] == INCONCLUSIVE, recs
    assert "--pin-app-id" in result["conclusions"][0], result["conclusions"]
    assert not any("NOT ENFORCED" in c for c in result["conclusions"]), result["conclusions"]
    clean(fake)

    # GitHub's branch-rules listing never shows the rule (its shape is an assumption of
    # this script). A refusal still proves itself; a merge that goes through does not.
    for scenario, verdict in (("enforced", PASS), ("owner-not-blocked", INCONCLUSIVE)):
        fake = FakeGitHub(scenario)

        def blind(method, path, body=None, token=None, real=fake.call):
            if "/rules/branches/" in path:
                return 200, []
            return real(method, path, body, token)
        fake.call = blind
        prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
        result = prober.run(None)
        recs = {rec["id"]: rec for rec in result["probes"]}
        assert recs["P1"]["verdict"] == verdict, recs["P1"]
        assert not any(c.startswith("NOT ENFORCED") for c in result["conclusions"]), result["conclusions"]
        if verdict == INCONCLUSIVE:
            assert result["conclusions"][0].startswith("INCONCLUSIVE on the central question"), result["conclusions"]
            assert recs["P2"]["verdict"] == INCONCLUSIVE, recs["P2"]
        clean(fake)

    # An unexpected response shape mid-run: clean up, keep the results, then raise.
    fake = FakeGitHub("enforced")

    def odd(method, path, body=None, token=None, real=fake.call):
        status, data = real(method, path, body, token)
        if method == "PUT" and "/contents/.github/workflows/" in path:
            return status, {}
        return status, data
    fake.call = odd
    prober = Prober(fake, fake.repo, options(), sleep=fake.sleep, clock=fake.clock, out=lambda *_: None)
    reported = []
    plain_report = prober.report
    prober.report = lambda out_dir: reported.append(plain_report(out_dir)) or reported[-1]
    try:
        prober.run(None)
    except KeyError:
        pass
    else:
        raise AssertionError("an unexpected response shape did not surface as an error")
    assert reported and [r["id"] for r in reported[0]["probes"]] == ["P0", "P1", "P2", "P3"], reported
    assert any("unexpected error" in n for n in reported[0]["notes"]), reported[0]["notes"]
    clean(fake)
    print("self-test passed: 19 cases; no writes on refusal or dry run; nothing left behind")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Probe whether GitHub can enforce a merge gate against the repository owner.",
        epilog="Read the docstring at the top of this file before a real run.")
    parser.add_argument("--repo", help="OWNER/NAME of a scratch repository")
    parser.add_argument("--i-know-this-is-a-scratch-repo", dest="scratch_ok", action="store_true",
                        help="required for a real run: lets the script write to --repo")
    parser.add_argument("--dry-run", action="store_true", help="only read; print what a real run would do")
    parser.add_argument("--self-test", action="store_true",
                        help="check this script's logic against an in-memory stand-in; touches nothing")
    parser.add_argument("--context", default="merge-gate-probe",
                        help="name of the required check (default: %(default)s)")
    parser.add_argument("--pin-app-id", type=int,
                        help="numeric id of the GitHub App the check is pinned to, for example the "
                             "pipeline's own App; default is a stand-in app that never reports here")
    parser.add_argument("--pin-app-slug", default="dependabot",
                        help="public app used as the stand-in when --pin-app-id is absent (default: %(default)s)")
    parser.add_argument("--timeout", type=int, default=420,
                        help="seconds to wait for the probe workflow's check (default: %(default)s)")
    parser.add_argument("--keep", action="store_true", help="skip cleanup, to look at the result in the UI")
    parser.add_argument("--out", default=".", help="directory for the results files (default: current)")
    opts = parser.parse_args(argv)

    if opts.self_test:
        self_test()
        return 0
    if not opts.repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", opts.repo):
        parser.error("--repo OWNER/NAME is required")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    opts.run_id = f"{stamp}-{secrets.token_hex(2)}"
    opts.session_token = os.environ.get(SESSION_TOKEN_ENV) or None
    prober = Prober(GhCli(), opts.repo, opts)
    try:
        if opts.dry_run:
            prober.dry_run()
        else:
            prober.run(opts.out)
    except Stop as stop:
        print(str(stop), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted; cleanup ran, but check the scratch repository for anything it lists "
              "as left behind", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())

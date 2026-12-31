#!/usr/bin/env python3
"""Tests for verify-propose-alert-resolutions.py (spec 150, T021)."""
from __future__ import annotations

import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    "verify_par", os.path.join(HERE, "verify-propose-alert-resolutions.py"))
gate = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gate)


class Gate(unittest.TestCase):
    def test_real_workflow_is_clean(self):
        self.assertEqual(gate.check_workflow(gate.load(gate.WORKFLOW)), [])

    def test_each_fixture_trips_its_check(self):
        for fname, want in gate.EXPECT.items():
            got = gate.fixture_problems(os.path.join(gate.FIXTURES, fname))
            self.assertIn(want, got, fname)

    def test_precondition_step_sets_only_what_its_script_reads(self):
        # T-MF113: VERDICTS_DIR and CHECKOUT_COMMIT were set on the
        # precondition step and read by no script, so they looked like a
        # commit binding that did not exist. They are removed; the step's
        # env names only what alert_proposals_precondition.py reads.
        job = gate.load(gate.WORKFLOW)["jobs"]["precondition"]
        steps = [s for s in job["steps"]
                 if gate.SCRIPTS["precondition"] in str(s.get("run", ""))]
        self.assertEqual(len(steps), 1)
        names = set(steps[0].get("env") or {})
        self.assertEqual(names, {"HANDOFF_DIR", "PROPOSALS_DIR",
                                 "PROPOSAL_DIGESTS"})
        with open(os.path.join(HERE, gate.SCRIPTS["precondition"]),
                  encoding="utf-8") as fh:
            script = fh.read()
        for name in names:
            self.assertIn('"{0}"'.format(name), script)

    def test_job_checks(self):
        self.assertIn("permissions-agent",
                      gate.check_job("agent", {"permissions": {
                          "contents": "write"}}))
        self.assertIn("security-events-write", gate.check_job(
            "publish", {"permissions": {"security-events": "write"}}))
        self.assertIn("precondition-no-credential", gate.check_job(
            "precondition", {"permissions": {}, "environment": "x"}))
        self.assertIn("no-fork-checkout", gate.check_job(
            "record", {"permissions": {}, "with": {
                "ref": "${{ github.event.pull_request.head.repo.full_name }}"
            }}))

    def test_branch_gaps(self):
        wf = "Refuse a run off the default branch"
        self.assertEqual(gate.branch_gaps(
            {"a": {"workflow": "Refuse a run"}}, wf), [])
        self.assertEqual(gate.branch_gaps(
            {"a": {"workflow": "absent"}}, wf), ["a"])
        self.assertEqual(gate.branch_gaps(
            {"a": {"test": "test_alert_class.py::no_such"}}, wf), ["a"])
        self.assertEqual(gate.branch_gaps(
            {"a": {"test": "nofile.py::t"}}, wf), ["a"])
        self.assertEqual(gate.branch_gaps({"a": {}}, wf), ["a"])

    def test_record_gating(self):
        job = {"permissions": {}, "run": "alert_proposals_record.py"}
        ok = "${{ !cancelled() && needs.select.result == 'success' }}"
        self.assertNotIn("record-gating",
                         gate.check_job("record", dict(job, **{"if": ok})))
        for bad in ("${{ !cancelled() && needs.publish.result == 'success' }}",
                    "${{ needs.select.result == 'success' }}",
                    ok.replace("}}", "&& needs.precondition.result == "
                               "'success' }}"), ""):
            self.assertIn("record-gating",
                          gate.check_job("record", dict(job, **{"if": bad})),
                          bad)
        up = {"uses": "actions/upload-artifact@v7",
              "with": {"name": "alert-settled-classes"}}
        self.assertIn("record-gating", gate.check_job("record", dict(
            job, **{"if": ok, "steps": [up]})))
        self.assertNotIn("record-gating", gate.check_job("record", dict(
            job, **{"if": ok, "steps": [dict(up, **{"if": "!cancelled()"})]})))

    def test_scanner_single_home(self):
        # T-MF19: the real precondition modules carry no scanner copy...
        self.assertEqual(gate.scanner_copies(gate._precondition_sources()), [])
        # The home's own item pattern, pasted alone, is caught too: its
        # spelling and the one the gate looks for must not drift apart.
        with open(os.path.join(os.path.dirname(gate.__file__),
                               gate.SCANNER_HOME), encoding="utf-8") as fh:
            pasted = [x for x in fh if x.startswith("_ITEM_RE = ")]
        self.assertEqual(len(pasted), 1)
        for line in (pasted[0], '_X = re.compile(r"^(\\s*)-\\s")\n'):
            self.assertEqual(gate.scanner_copies({"p/x.py": line}),
                             ["p/x.py"], line)
        # ...and a pasted copy is caught, by def or by the item pattern.
        self.assertEqual(gate.scanner_copies({
            "preconditions/_workflow.py": "def job_steps(text, job):\n",
            "preconditions/x.py": '_ITEM = re.compile(r"^(\\s*)-\\s")\n',
            "preconditions/ok.py": "from wc_alert_location import job_steps\n",
            "wc_alert_location.py": "def job_steps(text, job):\n"}),
            ["preconditions/_workflow.py", "preconditions/x.py"])

    def test_key_column_single_home(self):
        # T-MF83: the real precondition modules define _key_column only in
        # _workflow.py; a copy anywhere else among them is caught.
        self.assertEqual(gate.key_column_copies(
            gate._precondition_sources()), [])
        self.assertEqual(gate.key_column_copies({
            "preconditions/_workflow.py": "def _key_column(line):\n",
            "preconditions/no_actions_cache.py":
                "def _key_column(line):\n    return 0\n",
            "preconditions/step_before_agent.py":
                "  def  _key_column (first):\n",
            "preconditions/ok.py": "_key_column = _workflow._key_column\n"}),
            ["preconditions/no_actions_cache.py",
             "preconditions/step_before_agent.py"])

    def test_precondition_timeout_covers_shared_budget(self):
        # T-MF26: the job's timeout covers the shared deadline, the git
        # calls that may outlast it, and the margin.
        need = gate.precondition_worst_case() + gate.TIMEOUT_MARGIN
        minutes = -(-need // 60)
        job = {"permissions": {}, "run": "alert_proposals_precondition.py"}
        self.assertNotIn("precondition-timeout", gate.check_job(
            "precondition", dict(job, **{"timeout-minutes": minutes})))
        for bad in (minutes - 1, None, "20"):
            self.assertIn("precondition-timeout", gate.check_job(
                "precondition", dict(job, **{"timeout-minutes": bad})), bad)

    def test_suite_registered_in_both_gates_is_caught(self):
        # T-MF29: a suite runs under one gate only.
        sibling = open(gate.SIBLING_GATE, encoding="utf-8").read()
        self.assertEqual(gate.shared_suites(gate.TESTS, sibling), [])
        self.assertEqual(gate.shared_suites(
            gate.TESTS, 'TEST_MODULES = ["x", "test_alert_proposal"]\n'),
            ["test_alert_proposal"])
        self.assertIsNone(gate.shared_suites(gate.TESTS, "OTHER = []\n"))

    def test_agent_tool_scope(self):
        # T-MF63: the shipped agent job is scoped; each way of unscoping it
        # is caught.
        real = gate.load(gate.WORKFLOW)["jobs"]["agent"]
        self.assertTrue(gate.agent_tool_scope_ok(real))

        def job(allowed="Read(./**),Edit(/t/p.json)",
                denied="Bash,Read(//proc/**),Read(//sys/**),Read(//dev/**)",
                args="--model m --permission-mode default --max-turns 3"):
            return {"steps": [
                {"uses": "./.github/actions/wing-commander-tool-args",
                 "with": {"default-allowed-tools": allowed,
                          "default-disallowed-tools": denied}},
                {"uses": "anthropics/claude-code-action@v1",
                 "with": {"claude_args": args}}]}
        self.assertTrue(gate.agent_tool_scope_ok(job()))
        for allowed in ("Read,Edit(/t/p.json)", "Read(./**),Grep",
                        "Read(./**),Glob", "Read(//**)", "Grep(./**)"):
            self.assertFalse(gate.agent_tool_scope_ok(job(allowed=allowed)),
                             allowed)
        for gone in gate.DENIED_READS:
            denied = "Bash,Read(//proc/**),Read(//sys/**),Read(//dev/**)"
            self.assertFalse(gate.agent_tool_scope_ok(
                job(denied=denied.replace("," + gone, ""))), gone)
        for args in ("--model m --max-turns 3",
                     "--permission-mode auto --max-turns 3",
                     "--permission-mode defaultx"):
            self.assertFalse(gate.agent_tool_scope_ok(job(args=args)), args)
        self.assertFalse(gate.agent_tool_scope_ok({"steps": []}))
        self.assertIn("agent-tool-scope", gate.check_job("agent", job(
            allowed="Read,Grep,Glob")))

    def test_proposal_path_single_source(self):
        # T-MF94/95/96: the shipped agent job reads one step output for the
        # file allowance, the prompt and the upload; each way of splitting
        # them is caught.
        real = gate.load(gate.WORKFLOW)["jobs"]["agent"]
        self.assertTrue(gate.proposal_path_ok(real))
        self.assertNotIn("agent-proposal-path", gate.check_job("agent", real))
        out = "${{ steps.proposal.outputs.path }}"

        def job(allowed="Read(./**),Edit(/" + out + ")",
                prompt="Write exactly one JSON file at " + out + " now.",
                upload=out, step_id="proposal"):
            return {"steps": [
                {"id": step_id, "run": "echo path=x"},
                {"uses": "./.github/actions/wing-commander-tool-args",
                 "with": {"default-allowed-tools": allowed}},
                {"uses": "anthropics/claude-code-action@v1",
                 "with": {"prompt": prompt}},
                {"uses": "actions/upload-artifact@v7",
                 "with": {"name": "proposal-k", "path": upload}}]}
        self.assertTrue(gate.proposal_path_ok(job()))
        literal = "${{ runner.temp }}/proposals/${{ matrix.cls.key }}.json"
        for bad in (
                # the pre-T-MF94 shape: the path spelled out twice
                job(allowed="Read(./**),Edit(/" + literal + ")",
                    prompt="Write a file at " + literal, upload=literal),
                # allowance and prompt name different paths
                job(prompt="Write a file at " + literal),
                job(prompt="Write a file at ${{ steps.other.outputs.path }}"),
                job(upload=literal),
                job(step_id="elsewhere"),
                job(allowed="Read(./**)"),
                job(allowed="Read(./**),Edit(/" + out + "),Edit(/t/x)"),
                job(allowed="Read(./**),Edit(/" + out + "),Write(/t/x)"),
                # Claude Code matches no Write(<path>) rule: every proposal
                # is refused (runs 50684133380 and 50746512782)
                job(allowed="Read(./**),Write(/" + out + ")")):
            self.assertFalse(gate.proposal_path_ok(bad), bad)
            self.assertIn("agent-proposal-path", gate.check_job("agent", bad))
        self.assertIn("agent-proposal-path", gate.fixture_problems(
            os.path.join(gate.FIXTURES, "agent-proposal-path-split.yml")))

    def test_unhealthy_agent_run_uploads_no_proposal(self):
        # FR-012b: an agent that wrote its file and then errored or hit the
        # hard stop gets no draft, so the upload waits on the verdict.
        real = gate.load(gate.WORKFLOW)["jobs"]["agent"]
        self.assertNotIn("agent-proposal-verdict",
                         gate.check_job("agent", real))
        healthy = "steps.v.outputs.verdict == 'healthy'"

        def job(cond, vid="v"):
            return {"steps": [
                {"id": vid,
                 "uses": "./.github/actions/wing-commander-agent-verdict"},
                {"if": cond, "uses": "actions/upload-artifact@v7",
                 "with": {"name": "proposal-k", "path": "p"}}]}
        self.assertTrue(gate.proposal_upload_ok(
            job("!cancelled() && " + healthy)))
        for bad in (job("!cancelled()"), job("!cancelled() || " + healthy),
                    job("!cancelled() && steps.v.outputs.verdict != 'failed'"),
                    job("!cancelled() && " + healthy, vid="other"),
                    {"steps": []}):
            self.assertIn("agent-proposal-verdict",
                          gate.check_job("agent", bad), bad)

    def test_triggers(self):
        self.assertEqual(gate.check_triggers(
            {"on": {"schedule": [], "workflow_dispatch": {}}}), [])
        self.assertIn("triggers", gate.check_triggers(
            {"on": {"schedule": [], "issues": {}}}))


class SandboxGate(unittest.TestCase):
    """T-MF128 (i)-(iii): the sandbox and publish shape checks."""

    def real(self):
        return gate.load(gate.WORKFLOW)["jobs"]

    def problems(self, name, job, wf_text=""):
        return gate.check_job(name, job, wf_text)

    def test_real_sandbox_and_publish_are_clean(self):
        jobs = self.real()
        self.assertEqual(self.problems("sandbox", jobs["sandbox"]), [])
        self.assertEqual(self.problems("publish", jobs["publish"]), [])

    def test_credentials_in_the_sandbox_are_caught(self):
        # (i) contents: read alone (T-MF160), no secret, token, cache or
        # checkout.
        import copy
        base = self.real()["sandbox"]
        muts = [lambda j: j.update(permissions={"contents": "read",
                                                "actions": "read"}),
                lambda j: j.update(permissions={}),
                lambda j: j["steps"][-1].setdefault("env", {}).update(
                    GITHUB_TOKEN="${{ github.token }}"),
                lambda j: j["steps"][0].setdefault("env", {}).update(
                    T="${{ secrets.X }}"),
                lambda j: j["steps"][0].setdefault("env", {}).update(
                    T="${{ github.token }}"),
                lambda j: j["steps"].insert(0, {"uses": "actions/cache@v4"}),
                lambda j: j["steps"].insert(0, {"uses": "actions/checkout@v7"}),
                lambda j: j.update(environment="prod")]
        for mut in muts:
            job = copy.deepcopy(base)
            mut(job)
            self.assertIn("sandbox-no-credential",
                          self.problems("sandbox", job))

    def test_untrusted_step_and_outputs_are_held(self):
        # (i)/(ii) exactly one untrusted step, last, with an id; outputs
        # only from its outcome/conclusion, one per slot; no upload.
        import copy
        base = self.real()["sandbox"]
        run = base["steps"][-1]

        def check(mut):
            job = copy.deepcopy(base)
            mut(job)
            return "sandbox-verdict-from-outcome" in self.problems(
                "sandbox", job)
        self.assertTrue(check(lambda j: j["steps"].append(
            {"run": "echo after"})))
        self.assertTrue(check(lambda j: j["steps"].append(dict(run))))
        self.assertTrue(check(lambda j: j["steps"][-1].pop("id")))
        self.assertTrue(check(lambda j: j["steps"].insert(0, {
            "uses": "actions/upload-artifact@v7"})))
        self.assertTrue(check(lambda j: j["outputs"].update(
            v0="${{ steps.run.outputs.verdict }}")))
        self.assertTrue(check(lambda j: j["outputs"].update(
            v0=j["outputs"]["v1"])))
        self.assertTrue(check(lambda j: j["outputs"].update(
            v0="${{ matrix.p.slot == 0 && needs.precondition.outputs.base "
               "|| steps.run.outcome }}")))
        self.assertTrue(check(lambda j: j.pop("outputs")))
        self.assertTrue(check(lambda j: j["outputs"].update(
            verdict="${{ steps.run.outcome }}")))
        self.assertFalse(check(lambda j: j["outputs"].update(
            v0=j["outputs"]["v0"].replace("outcome", "conclusion"))))

    def test_untrusted_step_is_the_pinned_container_run(self):
        # T-MF146/T-MF157: one `docker run`, exactly the confinement
        # options, the checkout read-only as its only mount, a literal
        # `<name>:<tag>@sha256:<64 hex>` image, no env from the runner.
        import copy
        base = self.real()["sandbox"]
        good = base["steps"][-1]["run"]
        image = gate.container_image(good)
        self.assertIsNotNone(image)
        self.assertRegex(image, r"^python:3\.12-slim@sha256:[0-9a-f]{64}$")

        def bad(run=None, step=None, prep=None):
            job = copy.deepcopy(base)
            if run is not None:
                job["steps"][-1]["run"] = run
            if step:
                step(job["steps"][-1])
            if prep:
                prep(job["steps"][-2])
            return "sandbox-container" in self.problems("sandbox", job)
        self.assertFalse(bad())
        nodigest = good.replace(image, "python:3.12-slim")
        for run in (
                nodigest,
                good.replace(image, image.split("@")[0] + "@sha256:abc"),
                good.replace(image, "${{ vars.SANDBOX_IMAGE }}"),
                good.replace(image, "${{ env.SANDBOX_IMAGE }}"),
                good.replace(image, "$SANDBOX_IMAGE"),
                good.replace(image, "python@sha256:" + "a" * 64),
                good.replace("--rm", "--rm -e GITHUB_TOKEN"),
                good.replace("--rm", "--rm --env-file /x"),
                good.replace("--rm", "--rm --privileged"),
                good.replace("--rm", "--rm --pid host"),
                good.replace("--rm", "--rm --cap-add SYS_ADMIN"),
                good.replace("--rm", "--rm -v /:/host"),
                good.replace("--network none", "--network host"),
                good.replace("--network none ", ""),
                good.replace("--read-only ", ""),
                good.replace("--user 65534:65534", "--user 0:0"),
                good.replace(",readonly", ""),
                good.replace("--tmpfs /tmp ", ""),
                good + " || true",
                good + "; exit 0",
                "set +e\n" + good,
                good.replace("docker run", "podman run")):
            self.assertTrue(bad(run=run), run)
        self.assertTrue(bad(step=lambda s: s.update(
            env={"SANDBOX_IMAGE": image})))
        # T-MF147: a step allowed to fail cannot carry the verdict.
        self.assertTrue(bad(step=lambda s: s.update(
            {"continue-on-error": True})))
        # The argv file prepare writes is the one the container reads.
        self.assertTrue(bad(prep=lambda s: s["env"].update(
            ARGV_FILE="${{ runner.temp }}/argv.json")))

    def test_publish_reads_only_the_sandbox_outputs(self):
        # (iii) and T-MF130.
        import copy
        base = self.real()["publish"]
        self.assertIn("publish-verdict-source", self.problems(
            "publish", base, "name: precondition-verdicts"))
        job = copy.deepcopy(base)
        for s in job["steps"]:
            (s.get("env") or {}).pop("SANDBOX_OUTPUTS", None)
        self.assertIn("publish-verdict-source", self.problems("publish", job))
        job = copy.deepcopy(base)
        job["if"] = ("${{ !cancelled() && needs.precondition.result == "
                     "'success' }}")
        self.assertIn("publish-gating", self.problems("publish", job))
        job["if"] = ("${{ !cancelled() && needs.select.result == 'success' "
                     "&& needs.sandbox.result == 'success' }}")
        self.assertIn("publish-gating", self.problems("publish", job))

    def test_publish_checks_out_the_sandbox_base(self):
        # T-MF142: the checkout ref and SANDBOX_BASE both name the
        # precondition job's `base` output.
        import copy
        base = self.real()["publish"]
        self.assertNotIn("publish-base", self.problems("publish", base))
        job = copy.deepcopy(base)
        for s in job["steps"]:
            if str(s.get("uses", "")).startswith("actions/checkout"):
                s["with"]["ref"] = "${{ github.event.repository.default_branch }}"
        self.assertIn("publish-base", self.problems("publish", job))
        job = copy.deepcopy(base)
        for s in job["steps"]:
            (s.get("env") or {}).pop("SANDBOX_BASE", None)
        self.assertIn("publish-base", self.problems("publish", job))

    def test_publish_keeps_a_trusted_checkout_for_local_actions(self):
        # T-MF145: the sandbox base goes to its own path, `.` stays the
        # default branch checked out before any local action, and the
        # script is told the base path as BASE_DIR.
        import copy
        base = self.real()["publish"]
        self.assertNotIn("publish-base", self.problems("publish", base))

        def mutate(fn):
            job = copy.deepcopy(base)
            fn(job["steps"])
            return self.problems("publish", job)

        def base_into_dot(steps):
            # the pre-fix shape: only the sandbox base, checked out at `.`
            steps[:] = [s for s in steps if not (
                str(s.get("uses", "")).startswith("actions/checkout")
                and "path" not in (s.get("with") or {}))]
            for s in steps:
                if str(s.get("uses", "")).startswith("actions/checkout"):
                    s["with"].pop("path")
        self.assertIn("publish-base", mutate(base_into_dot))

        def no_base_dir(steps):
            for s in steps:
                (s.get("env") or {}).pop("BASE_DIR", None)
        self.assertIn("publish-base", mutate(no_base_dir))

        def guard_first(steps):
            guard = [s for s in steps
                     if str(s.get("uses", "")).startswith("./")][0]
            steps.remove(guard)
            steps.insert(0, guard)
        self.assertIn("publish-base", mutate(guard_first))

    def test_artifact_digests(self):
        # T-MF148/T-MF149: each producer records its artifact's sha256 in
        # its outputs and each consumer's script is handed it.
        import copy
        jobs = self.real()
        self.assertEqual(gate.digest_problems(jobs), [])

        def broken(fn):
            j = copy.deepcopy(jobs)
            fn(j)
            return gate.digest_problems(j)

        def env_pop(job, name):
            def fn(j):
                for s in j[job]["steps"]:
                    (s.get("env") or {}).pop(name, None)
            return fn
        cases = [
            lambda j: j["select"]["outputs"].pop("selection_sha256"),
            lambda j: j["publish"]["outputs"].pop("outcomes_sha256"),
            lambda j: j["agent"]["outputs"].pop("d3"),
            lambda j: j["agent"]["outputs"].__setitem__(
                "d1", j["agent"]["outputs"]["d0"]),
            lambda j: j["agent"]["outputs"].__setitem__(
                "d0", "${{ matrix.cls.slot == 0 && 'x' || '' }}"),
            env_pop("precondition", "PROPOSAL_DIGESTS"),
            env_pop("sandbox", "PROPOSAL_SHA256"),
            env_pop("publish", "SELECTION_SHA256"),
            env_pop("publish", "PROPOSAL_DIGESTS"),
            env_pop("record", "SELECTION_SHA256"),
            env_pop("record", "OUTCOMES_SHA256"),
        ]
        for n, fn in enumerate(cases):
            self.assertEqual(broken(fn), ["artifact-digests"], n)

    def test_untrusted_job_uploads_nothing(self):
        # T-MF150: a job that runs untrusted code uploads no artifact.
        import copy
        jobs = self.real()
        self.assertEqual(gate.untrusted_upload_jobs(jobs), [])
        j = copy.deepcopy(jobs)
        j["sandbox"]["steps"].insert(0, {
            "uses": "actions/upload-artifact@v7",
            "with": {"name": "proposal-x", "path": "p"}})
        self.assertEqual(gate.untrusted_upload_jobs(j), ["sandbox"])
        self.assertIn("untrusted-no-upload", gate.check_workflow(
            dict(gate.load(gate.WORKFLOW), jobs=j)))
        other = {"x": {"steps": [{"run": "docker run --rm img"},
                                 {"uses": "actions/upload-artifact@v7"}]}}
        self.assertEqual(gate.untrusted_upload_jobs(other), ["x"])

    def test_guard_and_kill_switch_before_the_mint(self):
        # T-MF154: the watch guard runs, and the kill switch is checked,
        # before the App token is minted.
        import copy
        base = self.real()["publish"]
        self.assertNotIn("mint-order", self.problems("publish", base))

        def mint_first(job):
            mint = [s for s in job["steps"] if "create-github-app-token"
                    in str(s.get("uses", ""))][0]
            job["steps"].remove(mint)
            job["steps"].insert(0, mint)

        def no_switch(job):
            for s in job["steps"]:
                if "create-github-app-token" in str(s.get("uses", "")):
                    s.pop("if", None)
        for fn in (mint_first, no_switch):
            job = copy.deepcopy(base)
            fn(job)
            self.assertIn("mint-order", self.problems("publish", job))

    def test_select_fetch_reports_its_status(self):
        # T-MF151: no `|| true`, and select reads the fetch step's status.
        import copy
        base = self.real()["select"]
        self.assertNotIn("select-fetch", self.problems("select", base))
        job = copy.deepcopy(base)
        for s in job["steps"]:
            if "fetch" in str(s.get("run", "")):
                s["run"] += " || true"
        self.assertIn("select-fetch", self.problems("select", job))
        job = copy.deepcopy(base)
        for s in job["steps"]:
            (s.get("env") or {}).pop("PREVIOUS_FETCH", None)
        self.assertIn("select-fetch", self.problems("select", job))

    def test_header_permissions_match_the_jobs(self):
        # T-MF144: the header's permission lines name each job's real
        # permissions, including contents: read on read and select.
        with open(gate.WORKFLOW, encoding="utf-8") as fh:
            text = fh.read()
        self.assertEqual(gate.header_permission_gaps(text), [])
        old = text.replace(
            "security-events: read, contents: read; no model",
            "security-events: read, nothing else; no model")
        self.assertIn("read", gate.header_permission_gaps(old))
        old = text.replace("pull-requests: read, contents: read; picks",
                           "pull-requests: read; picks")
        self.assertIn("select", gate.header_permission_gaps(old))

    def test_checkout_or_fetch_needs_exactly_contents_read(self):
        # T-MF160: on d255e38 precondition, sandbox, publish and record held
        # `permissions: {}` while checking out or fetching.
        import copy
        jobs = self.real()
        self.assertEqual(gate.contents_read_gaps(jobs), [])
        for name in ("precondition", "sandbox", "publish", "record"):
            self.assertEqual(jobs[name]["permissions"], {"contents": "read"})
            old = copy.deepcopy(jobs)
            old[name]["permissions"] = {}
            self.assertEqual(gate.contents_read_gaps(old), [name])
            self.assertIn("contents-read", gate.check_workflow(
                {"on": {"schedule": [], "workflow_dispatch": {}},
                 "permissions": {}, "jobs": old}))
            more = copy.deepcopy(jobs)
            more[name]["permissions"] = {"contents": "read",
                                         "pull-requests": "read"}
            self.assertEqual(gate.contents_read_gaps(more), [name])
            write = copy.deepcopy(jobs)
            write[name]["permissions"] = {"contents": "write"}
            self.assertEqual(gate.contents_read_gaps(write), [name])
        # A job that neither checks out nor fetches holds no contents scope.
        bare = {"steps": [{"run": "echo hi"}]}
        self.assertEqual(gate.contents_read_gaps({"x": dict(bare)}), [])
        self.assertEqual(gate.contents_read_gaps(
            {"x": dict(bare, permissions={"contents": "read"})}), ["x"])
        fetch = {"steps": [{"run": "git fetch -q origin main"}]}
        self.assertEqual(gate.contents_read_gaps({"x": fetch}), ["x"])
        self.assertEqual(gate.contents_read_gaps(
            {"x": dict(fetch, permissions={"contents": "read"})}), [])
        # read and select keep only their own API scopes on top.
        more = copy.deepcopy(jobs)
        more["read"]["permissions"]["actions"] = "read"
        self.assertEqual(gate.contents_read_gaps(more), ["read"])

    def test_read_runs_the_register_preconditions_tokenless(self):
        # T-MF162: read drops a matched alert only on its entry's verdict,
        # which a token-free step before the grouping step computes.
        import copy
        base = self.real()["read"]
        self.assertNotIn("read-verdicts", self.problems("read", base))
        pre = [i for i, s in enumerate(base["steps"])
               if gate.REGISTER_PRECONDITIONS in str(s.get("run", ""))][0]

        def drop(j):
            del j["steps"][pre]

        def token(j):
            j["steps"][pre]["env"]["GH_TOKEN"] = "${{ github.token }}"

        def late(j):
            j["steps"].append(j["steps"].pop(pre))

        def other_dir(j):
            j["steps"][pre]["env"]["VERDICTS_DIR"] = "/elsewhere"

        def no_commit(j):
            j["steps"][pre]["env"].pop("CHECKOUT_COMMIT")
        for mut in (drop, token, late, other_dir, no_commit):
            job = copy.deepcopy(base)
            mut(job)
            self.assertIn("read-verdicts", self.problems("read", job),
                          mut.__name__)

    def test_header_names_contents_read_on_the_fetching_jobs(self):
        # T-MF160: the header said `permissions {}` for these four jobs.
        with open(gate.WORKFLOW, encoding="utf-8") as fh:
            text = fh.read()
        old = text.replace("#   record        contents: read, for its "
                           "checkout;", "#   record        permissions {};")
        self.assertNotEqual(old, text)
        self.assertIn("record", gate.header_permission_gaps(old))
        old = text.replace("#   sandbox       contents: read, for its fetch",
                           "#   sandbox       permissions {}, for its fetch")
        self.assertNotEqual(old, text)
        self.assertIn("sandbox", gate.header_permission_gaps(old))

    def test_lint_comment_names_the_jobs(self):
        # T-MF143: the comment in lint-workflows.yml said six jobs.
        with open(gate.LINT, encoding="utf-8") as fh:
            text = fh.read()
        self.assertTrue(gate.lint_comment_ok(text))
        self.assertFalse(gate.lint_comment_ok(
            "      # runs only on schedule and workflow_dispatch, in six jobs"
            " split by\n      # credential\n"))

    def test_sandbox_timeout_covers_one_precondition(self):
        need = gate.sandbox_worst_case() + gate.TIMEOUT_MARGIN
        minutes = -(-need // 60)
        import copy
        job = copy.deepcopy(self.real()["sandbox"])
        job["timeout-minutes"] = minutes
        self.assertNotIn("sandbox-timeout", self.problems("sandbox", job))
        job["timeout-minutes"] = minutes - 1
        self.assertIn("sandbox-timeout", self.problems("sandbox", job))


if __name__ == "__main__":
    unittest.main()

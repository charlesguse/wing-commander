"""Job-level `if:` gating: evaluate the REAL expressions from the workflow.

Expressions are read out of the YAML (never retyped), evaluated by
wc_gha_expr (the one evaluator; this file translated them to Python and
`eval`-ed them until the code review of #940), and driven through each
quickstart scenario's job-result matrix. GitHub semantics modelled:
  * a skipped/never-run job's `needs.X.outputs.Y` renders as the empty string
  * an unset `steps.X.outputs.Y` (a step that has not run yet) also renders
    as the empty string, the same way
  * `needs.X.result` is one of success | failure | cancelled | skipped
  * a job with a custom `if:` does NOT get the implicit success() check
"""
import os
import subprocess
import re
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from wc_gha_expr import evaluate_if as gha_evaluate_if  # noqa: E402

REPO = subprocess.run(
    ["git", "-C", os.path.dirname(os.path.abspath(__file__)), "rev-parse", "--show-toplevel"],
    capture_output=True, text=True, check=True).stdout.strip()
STAGE = os.path.join(REPO, ".github", "workflows", "auto-update-spec-kit.yml")
WRAP = os.path.join(REPO, ".github", "workflows", "wing-commander-auto-update-spec-kit.yml")
CONTRACT = os.path.join(REPO, "specs", "027-auto-update-spec-kit", "contracts",
                        "auto-update-spec-kit-workflow.md")
ARCHITECTURE = os.path.join(REPO, "docs", "architecture.md")

PASS = FAIL = 0
FAILED = []


def load_ifs(path):
    doc = yaml.safe_load(open(path, encoding="utf-8"))
    return {name: str(job.get("if", "")).strip() for name, job in doc["jobs"].items()}


def load_step_ifs(path, job):
    """[(step name, if-expression)] for one job, in file order."""
    doc = yaml.safe_load(open(path, encoding="utf-8"))
    return [(s.get("name", "<unnamed>"), str(s.get("if", "")).strip())
            for s in doc["jobs"][job]["steps"]]


class _Ctx(dict):
    """A scenario's context, read the way lookup() renders an unset
    reference. always() holds; cancelled() is false: no scenario in this
    file models an actually-cancelled workflow run (spec 058's entry jobs
    gained !cancelled() so they tolerate a skipped
    verify-image-prerequisites, Gate 15)."""

    def get(self, key, default=None):
        return lookup(key, self)


def evaluate(expr, ctx, cancelled=False):
    """Whether an `if:` lets its job or step run, by wc_gha_expr.
    `cancelled`: the run itself was cancelled (cancelled() holds)."""
    if not expr:
        return not cancelled  # no `if:` == implicit success(), false once cancelled
    # `known`: a reference outside these contexts fails loud, as the
    # retired eval's NameError did, never a guessed "" (code review of
    # #954, round 14).
    return gha_evaluate_if(
        expr, _Ctx(ctx, **{"always()": True, "cancelled()": cancelled}),
        known=_KNOWN)


_KNOWN = ("inputs.", "needs.", "vars.", "steps.", "github.")


def lookup(ref, ctx):
    if ref in ctx:
        return ctx[ref]
    if ref == "needs.prepare-candidate.result":
        # The owner's decision of 2026-12-01 put prepare's CLI step in its
        # own credential-free job, which runs exactly when prepare's own
        # guards hold. A scenario that names no result for it models the
        # job as having succeeded; the scenarios that test its failure,
        # cancellation or skip name one.
        return "success"
    if ref == "needs.verify-image-prerequisites.result":
        # spec 058: the check job now carries a job-level
        # `if: inputs.container-image != ''`, so on the default
        # no-container-image path every scenario in this file sees it
        # 'skipped' — every real dependent's `if:` checks `!= 'failure'`
        # (never `== 'success'`), so 'skipped' and 'success' evaluate
        # identically here and no scenario needs to distinguish them. This
        # simulator reads each job's `if:` in isolation and has no model of
        # GitHub suppressing a job whose needs-CLOSURE contains a skipped
        # one (the #224 blind spot); Gate 15 and Gate 186 cover that shape,
        # and a scenario here proves nothing about it either way.
        return "skipped"
    # unset needs.*.outputs.* / inputs.* render as empty string
    return ""


def scenario(label, ifs, ctx, expected, cancelled=False):
    """expected: {job: True/False}; `cancelled`: the run was cancelled."""
    global PASS, FAIL
    print("\n--- %s ---" % label)
    for job, want in expected.items():
        got = evaluate(ifs[job], ctx, cancelled)
        ok = got == want
        if ok:
            PASS += 1
            print("    ok   %-14s runs=%-5s" % (job, got))
        else:
            FAIL += 1
            FAILED.append("%s / %s" % (label, job))
            print("    FAIL %-14s runs=%-5s expected %s\n         if: %s" % (job, got, want, ifs[job]))


def step_scenario(label, steps, ctx, expected_running):
    """Assert the EXACT set of steps that run, by name.

    Job-level gating alone is not enough for `act`: it is the one job with
    four mutually exclusive arms (rollback / bump / verify-failed /
    prepare-failed) selected entirely by step `if:`. Widening the job gate
    to admit a new arm silently admits it to every pre-existing step too,
    and the failure mode is ugly — download-artifact looking for a bundle a
    failed prepare never uploaded, or a callout posting to an empty issue
    number. Asserting the exact set (not a subset) also means a step added
    later with no `if:` fails here rather than firing on every arm.
    """
    global PASS, FAIL
    print("\n--- %s ---" % label)
    got = {name for name, expr in steps if evaluate(expr, ctx)}
    want = set(expected_running)
    if got == want:
        PASS += 1
        print("    ok   %d step(s) run: %s" % (len(got), ", ".join(sorted(got))))
    else:
        FAIL += 1
        FAILED.append(label)
        print("    FAIL step set mismatch")
        for extra in sorted(got - want):
            print("         unexpectedly RUNS: %s" % extra)
        for missing in sorted(want - got):
            print("         unexpectedly SKIPPED: %s" % missing)


# Steps with no `if:` at all — the shared bootstrap every act arm needs.
ACT_ALWAYS = [
    "Checkout consumer repository (bootstrap, default token)",
    "Resolve pipeline ref",
    "Checkout pipeline repository (shared composite actions)",
    "Wing Commander context",
    "Resolve default branch",
]


def act_steps(ifs_steps, ctx, arm):
    step_scenario("act steps — %s" % arm, ifs_steps, ctx, ACT_ALWAYS + {
        "prepare failed": [
            "Label the issue as failed (prepare failed)",
            "Comment the prepare failure on the issue",
            "Apply the failed label (prepare failed)",
            "Record the failed version in the tracking marker",
        ],
        "verify failed": [
            "Download prepared branch bundle",
            "Download verify diagnostics",
            "Load verify diagnostics",
            "Fetch prepared branch from bundle",
            "Label the issue as failed",
            "Comment verification failure on the issue",
            "Apply the failed label",
            "Record the failed version in the tracking marker",
        ],
        "verify passed": [
            "Download prepared branch bundle",
            "Download verify diagnostics",
            "Load verify diagnostics",
            "Fetch prepared branch from bundle",
            "Check for a pre-existing branch or pull request",
            "Open version-bump PR",
        ],
        # 035-auto-update-pr-guard (US4): the preflight step's own gate is
        # identical to "Open version-bump PR"'s base condition, so it always
        # runs alongside it — but when it BLOCKS, "Open version-bump PR"
        # must NOT, and the decline steps must run instead.
        "verify passed, preflight blocked": [
            "Download prepared branch bundle",
            "Download verify diagnostics",
            "Load verify diagnostics",
            "Fetch prepared branch from bundle",
            "Check for a pre-existing branch or pull request",
            "Decline — a pre-existing branch or pull request blocks this candidate",
            "Post the preflight decline on the issue",
        ],
        # spec 142: the sidecar guard after the rollback's git placement
        # shares its `if:`, so it runs on the rollback arm too.
        "rollback": ["Rollback (health-check failed)",
                     "Verify the pipeline checkout survived the rollback step"],
    }[arm])


def contract_checks(text, stage_doc):
    """[(label, ok, detail)] for the 027 contract against the workflows."""
    out = []
    m = re.search(r"## Trigger contract[^\n]*\n+```yaml\n(.*?)```", text, re.S)
    wrap_doc = yaml.safe_load(open(WRAP, encoding="utf-8"))
    block = yaml.safe_load(m.group(1)) if m else None
    for key, shown in ((True, "on:"), ("jobs", "jobs:")):
        want = wrap_doc.get(key)
        got = (block or {}).get(key) if isinstance(block, dict) else None
        out.append(("Trigger contract %s equals the wrapper's" % shown,
                    got == want and want is not None,
                    "contract %r != wrapper %r" % (got, want)))
    run_model = None
    for st in stage_doc["jobs"]["comment-reply"]["steps"]:
        if st.get("name") == "Interpret the maintainer's reply":
            mm = re.search(r"--model\s+(\S+)", str((st.get("with") or {}).get("claude_args") or ""))
            run_model = mm.group(1) if mm else None
    mc = re.search(r"### `comment-reply` job.*?^3\. `([^`]+)`", text, re.S | re.M)
    doc_model = mc.group(1) if mc else None
    out.append(("comment-reply step 3 names the step's --model",
                bool(run_model) and doc_model == run_model,
                "contract %r != workflow %r" % (doc_model, run_model)))
    out.extend(binding_checks(text, stage_doc, "contract"))
    return out


# A sentence that names a job and says it keeps its `environment:` binding.
KEEPS_BINDING_RE = re.compile(
    r"`([a-z][a-z0-9-]*)`[^.]*?\bkeeps\s+(?:its|the)\s+`environment:`\s+binding", re.S)


def binding_checks(text, stage_doc, where):
    """[(label, ok, detail)]: every job `text` says keeps its environment:
    binding binds one in the workflow. #1442 unbound verify; a document
    still saying it keeps the binding sends a maintainer to restore it,
    which Gate 152 fails."""
    jobs = stage_doc["jobs"]
    out = []
    for m in KEEPS_BINDING_RE.finditer(text):
        job = m.group(1)
        if job in jobs:
            out.append(("%s: `%s` keeps its environment: binding, as the workflow does"
                        % (where, job), "environment" in jobs[job],
                        "the workflow's %s job binds no environment" % job))
    return out


def main():
    ifs = load_ifs(STAGE)
    wrap = load_ifs(WRAP)
    print("Expressions under test (verbatim from the workflow):")
    for k, v in ifs.items():
        print("  %-14s if: %s" % (k, re.sub(r"\s+", " ", v) or "(none)"))
    print("  %-14s if: %s" % ("[wrapper]", re.sub(r"\s+", " ", wrap["auto-update-spec-kit"])))

    # ---- Scenario 1: nothing newer ------------------------------------
    scenario("Scenario 1 — up to date: detect runs, everything after it stops", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "false",
        "needs.settle.result": "skipped", "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "skipped", "needs.prepare.result": "skipped",
        "needs.verify.result": "skipped",
    }, {"health-check": True, "detect": True, "settle": False, "evaluate-path": False,
        "prepare": False, "verify": False, "act": False, "pr-merged": False, "comment-reply": False})

    # ---- Scenario 2/3/4: settling -------------------------------------
    scenario("Scenario 2/4 — detected but not settled: stops before evaluate-path", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "false",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "skipped", "needs.prepare.result": "skipped",
        "needs.verify.result": "skipped",
    }, {"health-check": True, "detect": True, "settle": True, "evaluate-path": False,
        "prepare": False, "verify": False, "act": False})

    # ---- Scenario 5: clean bump all the way through --------------------
    scenario("Scenario 5 — settled clean-bump, verification passes: act opens the PR", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "success", "needs.verify.result": "success",
    }, {"health-check": True, "detect": True, "settle": True, "evaluate-path": True,
        "prepare": True, "verify": True, "act": True})

    # ---- Scenario 6: verification fails --------------------------------
    scenario("Scenario 6 — verify job succeeds with passed=false: act runs the failure branch", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "success", "needs.verify.result": "success",
        "needs.verify.outputs.passed": "false",
    }, {"prepare": True, "verify": True, "act": True})

    # ---- Scenario 8: health-check fails --------------------------------
    scenario("Scenario 8 — health-check fails: chain short-circuits straight to act's rollback", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "false",
        "needs.detect.result": "skipped", "needs.settle.result": "skipped",
        "needs.comment-reply.result": "skipped", "needs.evaluate-path.result": "skipped",
        "needs.prepare.result": "skipped", "needs.verify.result": "skipped",
    }, {"health-check": True, "detect": False, "settle": False, "evaluate-path": False,
        "prepare": False, "verify": False, "act": True})

    # ---- Scenario 12: ambiguous options --------------------------------
    scenario("Scenario 12 — ambiguous-options: no prepare, no verify, no act (no silent adoption)", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "ambiguous-options",
        "needs.prepare.result": "skipped", "needs.verify.result": "skipped",
    }, {"evaluate-path": True, "prepare": False, "verify": False, "act": False})

    scenario("needs-migration — routed to a human, nothing prepared or acted on", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "needs-migration",
        "needs.prepare.result": "skipped", "needs.verify.result": "skipped",
    }, {"prepare": False, "verify": False, "act": False})

    # ---- 035-auto-update-pr-guard: guard-skip outcome routing ----------
    scenario("guard-skip: no prepare, no verify, no act (US1, same 'route to a human' matrix as ambiguous-options)", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "guard-skip",
        "needs.prepare.result": "skipped", "needs.verify.result": "skipped",
    }, {"evaluate-path": True, "prepare": False, "verify": False, "act": False})

    scenario("no matching open PR: proceeds through prepare/verify/act exactly as clean-bump (US1 Acceptance #4)", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "success", "needs.verify.result": "success",
    }, {"evaluate-path": True, "prepare": True, "verify": True, "act": True})

    # ---- evaluate-path's own guard step, at step level (US1, FR-004) ---
    # Job-level gating alone would not catch a regression that widens the
    # job's outcome switch but forgets the step-level `if:` — the guard
    # must suppress the judgment step ITSELF (FR-004), not just its
    # downstream outcome. Only the two billed steps are asserted here
    # (not the full step set act_steps() checks) because evaluate-path has
    # many always-run bootstrap steps with no `if:` of their own that are
    # irrelevant to this guard.
    ep_steps = load_step_ifs(STAGE, "evaluate-path")
    ep_billed = [(n, e) for n, e in ep_steps
                 if n in ("Fetch candidate release notes", "Decide upgrade path")]
    print("\nevaluate-path billed-step gates (verbatim from the workflow):")
    for name, expr in ep_billed:
        print("  %-32s if: %s" % (name, re.sub(r"\s+", " ", expr) or "(none)"))

    step_scenario("evaluate-path steps — guard fires: billed steps do not run", ep_billed, {
        "steps.entry.outputs.resumed": "false",
        "steps.guard.outputs.skip": "true",
    }, [])

    step_scenario("evaluate-path steps — no matching PR: billed steps run", ep_billed, {
        "steps.entry.outputs.resumed": "false",
        "steps.guard.outputs.skip": "false",
    }, ["Fetch candidate release notes", "Decide upgrade path"])

    # ---- Scenario 9: pr-merged ----------------------------------------
    scenario("Scenario 9 — merged PR", ifs, {
        "inputs.trigger": "pr-merged", "inputs.pr-merged": True,
        "needs.health-check.result": "skipped", "needs.verify.result": "skipped",
        "needs.settle.result": "skipped", "needs.comment-reply.result": "skipped",
        "needs.detect.result": "skipped", "needs.evaluate-path.result": "skipped",
        "needs.prepare.result": "skipped",
    }, {"pr-merged": True, "health-check": False, "detect": False, "act": False, "comment-reply": False})

    scenario("Scenario 9b — PR closed WITHOUT merging: pr-merged does not run", ifs, {
        "inputs.trigger": "pr-merged", "inputs.pr-merged": False,
        "needs.health-check.result": "skipped", "needs.verify.result": "skipped",
        "needs.settle.result": "skipped", "needs.comment-reply.result": "skipped",
        "needs.detect.result": "skipped", "needs.evaluate-path.result": "skipped",
        "needs.prepare.result": "skipped",
    }, {"pr-merged": False, "act": False})

    # ---- Scenario 13: commenter verification ---------------------------
    base_cr = {
        "inputs.trigger": "comment-reply",
        "needs.health-check.result": "skipped", "needs.detect.result": "skipped",
        "needs.settle.result": "skipped", "needs.evaluate-path.result": "skipped",
        "needs.prepare.result": "skipped", "needs.verify.result": "skipped",
        "needs.comment-reply.result": "skipped",
    }
    for assoc, cid, aid, want, label in [
        ("OWNER", "1", "1", True, "OWNER"),
        ("MEMBER", "9", "1", True, "MEMBER"),
        ("COLLABORATOR", "9", "1", True, "COLLABORATOR"),
        # Owner decision 2026-11-25 (#890) and spec 134: the issue's own
        # author gets no exception.
        ("NONE", "7", "7", False, "non-maintainer who IS the issue author"),
        ("CONTRIBUTOR", "7", "7", False, "CONTRIBUTOR who IS the issue author"),
        ("", "7", "7", False, "empty association, matching ids"),
        ("NONE", "9", "1", False, "drive-by NONE"),
        ("CONTRIBUTOR", "9", "1", False, "CONTRIBUTOR"),
        ("FIRST_TIME_CONTRIBUTOR", "9", "1", False, "FIRST_TIME_CONTRIBUTOR"),
    ]:
        ctx = dict(base_cr, **{"inputs.commenter-association": assoc,
                               "inputs.commenter-id": cid, "inputs.issue-author-id": aid})
        scenario("Scenario 13 — commenter=%s" % label, ifs, ctx, {"comment-reply": want})

    # ---- Scenario 13 resume re-entry -----------------------------------
    scenario("Scenario 13 — verified reply resumes evaluate-path -> prepare -> verify -> act", ifs, {
        "inputs.trigger": "comment-reply", "inputs.commenter-association": "OWNER",
        "inputs.commenter-id": "1", "inputs.issue-author-id": "1",
        "needs.health-check.result": "skipped", "needs.health-check.outputs.pinned-ok": "",
        "needs.detect.result": "skipped", "needs.settle.result": "skipped",
        "needs.comment-reply.result": "success", "needs.comment-reply.outputs.resumed": "true",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "success", "needs.verify.result": "success",
    }, {"comment-reply": True, "evaluate-path": True, "prepare": True, "verify": True, "act": True})

    scenario("Scenario 13b — unrecognized reply: resumed!=true, chain does not re-enter", ifs, {
        "inputs.trigger": "comment-reply", "inputs.commenter-association": "OWNER",
        "inputs.commenter-id": "1", "inputs.issue-author-id": "1",
        "needs.health-check.result": "skipped", "needs.settle.result": "skipped",
        "needs.comment-reply.result": "success", "needs.comment-reply.outputs.resumed": "",
        "needs.evaluate-path.result": "skipped", "needs.prepare.result": "skipped",
        "needs.verify.result": "skipped",
    }, {"comment-reply": True, "evaluate-path": False, "prepare": False, "act": False})

    # ---- prepare failure (#157 defect 1) -------------------------------
    # verify is gated on `prepare.result == 'success'`, so it stays skipped
    # here — that is correct and unchanged. What must NOT happen is act
    # skipping too: that was the silent-death path, where the lifecycle
    # issue kept reading "waiting for the patch stream to settle" forever.
    scenario("prepare FAILS (e.g. uvx/spec-kit CLI assumption wrong): act still reports", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "failure", "needs.verify.result": "skipped",
    }, {"prepare": True, "verify": False, "act": True})

    # Same, reached through the resumed-reply re-entry rather than the
    # schedule: health-check is skipped there, so `pinned-ok` is the empty
    # string and act's rollback arm must not be what carries it.
    scenario("prepare FAILS after a resumed reply: act still reports", ifs, {
        "inputs.trigger": "comment-reply", "inputs.commenter-association": "OWNER",
        "inputs.commenter-id": "1", "inputs.issue-author-id": "1",
        "needs.health-check.result": "skipped", "needs.health-check.outputs.pinned-ok": "",
        "needs.detect.result": "skipped", "needs.settle.result": "skipped",
        "needs.comment-reply.result": "success", "needs.comment-reply.outputs.resumed": "true",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "failure", "needs.verify.result": "skipped",
    }, {"evaluate-path": True, "prepare": True, "verify": False, "act": True})

    # prepare CANCELLED is deliberately still a no-act path: a cancellation
    # is a human stopping the run, not an outcome the issue needs narrating.
    scenario("prepare CANCELLED: act does not run", ifs, {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
        "needs.prepare.result": "cancelled", "needs.verify.result": "skipped",
    }, {"prepare": True, "verify": False, "act": False})

    # ---- the credential-free candidate jobs (owner decision, 2026-12-01) --
    # A failed credential-free job must not strand the reporting below it:
    # prepare and e2e-stage still run (their "Require ..." steps then fail
    # them), so act's prepare-failure arm and verify's stage arm report.
    cand = {
        "inputs.trigger": "scheduled",
        "needs.health-check.result": "success", "needs.health-check.outputs.pinned-ok": "true",
        "needs.detect.result": "success", "needs.detect.outputs.newer": "true",
        "needs.settle.result": "success", "needs.settle.outputs.settled": "true",
        "needs.comment-reply.result": "skipped",
        "needs.evaluate-path.result": "success", "needs.evaluate-path.outputs.outcome": "clean-bump",
    }
    scenario("prepare-candidate runs exactly when prepare would", ifs, dict(cand),
             {"prepare-candidate": True, "prepare": True})
    scenario("prepare-candidate does not run without a clean-bump", ifs, dict(
        cand, **{"needs.evaluate-path.outputs.outcome": "ambiguous-options"}),
        {"prepare-candidate": False, "prepare": False})
    scenario("prepare-candidate FAILS: prepare still runs, so act's prepare arm reports",
             ifs, dict(cand, **{"needs.prepare-candidate.result": "failure",
                                "needs.prepare.result": "failure",
                                "needs.verify.result": "skipped"}),
             {"prepare": True, "verify": False, "act": True})
    # A cancelled run is not a failure: a cancelled (or skipped) candidate
    # job leaves prepare skipped, so act narrates nothing -- as "prepare
    # CANCELLED: act does not run" below holds for prepare itself.
    scenario("prepare-candidate CANCELLED: prepare does not run, act does not report",
             ifs, dict(cand, **{"needs.prepare-candidate.result": "cancelled",
                                "needs.prepare.result": "skipped",
                                "needs.verify.result": "skipped"}),
             {"prepare": False, "verify": False, "act": False})
    scenario("prepare-candidate skipped: prepare does not run either", ifs, dict(
        cand, **{"needs.prepare-candidate.result": "skipped"}), {"prepare": False})
    e2e = {"needs.prepare.result": "success", "needs.prepare.outputs.release-type": "minor",
           "inputs.e2e-scratch-repo": "o/scratch"}
    scenario("e2e-scaffold and e2e-agent run for a minor bump with a scratch repository",
             ifs, dict(e2e, **{"needs.e2e-scaffold.result": "success"}),
             {"e2e-scaffold": True, "e2e-agent": True, "e2e-stage": True})
    scenario("e2e-scaffold does NOT run for a patch bump", ifs, dict(
        e2e, **{"needs.prepare.outputs.release-type": "patch"}),
        {"e2e-scaffold": False, "e2e-stage": False})
    scenario("no scratch repository: no scaffold or agent run, e2e-stage still reports it",
             ifs, dict(e2e, **{"inputs.e2e-scratch-repo": "",
                               "needs.e2e-scaffold.result": "skipped",
                               "needs.e2e-agent.result": "skipped"}),
             {"e2e-scaffold": False, "e2e-agent": False, "e2e-stage": True})
    scenario("e2e-scaffold FAILS: no agent run, e2e-stage still runs and fails for it",
             ifs, dict(e2e, **{"needs.e2e-scaffold.result": "failure",
                               "needs.e2e-agent.result": "skipped"}),
             {"e2e-agent": False, "e2e-stage": True})
    scenario("e2e-agent FAILS: e2e-stage still runs, so the scaffold still reaches the "
             "scratch branch (FR-022)", ifs, dict(
                 e2e, **{"needs.e2e-scaffold.result": "success",
                         "needs.e2e-agent.result": "failure"}),
             {"e2e-stage": True})
    scenario("verify still runs when e2e-agent failed behind e2e-stage", ifs, dict(
        e2e, **{"needs.e2e-agent.result": "failure", "needs.e2e-stage.result": "failure"}),
        {"verify": True})
    # A run cancelled while e2e-agent runs: e2e-stage, which mints the App
    # and scratch tokens and pushes to the scratch repository, must not start
    # (code review pass 2 of #1433); verify still runs and reports.
    scenario("run CANCELLED during e2e-agent: e2e-stage does not start, verify reports",
             ifs, dict(e2e, **{"needs.e2e-scaffold.result": "success",
                               "needs.e2e-agent.result": "cancelled",
                               "needs.e2e-stage.result": "skipped"}),
             {"e2e-scaffold": False, "e2e-agent": False, "e2e-stage": False,
              "verify": True}, cancelled=True)

    # Step level: e2e-stage's guards. Only the agent-output pair is gated on
    # a pass; every other step -- the scaffold push and both "Require ..."
    # steps included -- runs on the default success() gate, so the scaffold
    # is pushed and a failed agent job then fails e2e-stage.
    stage_steps = load_step_ifs(STAGE, "e2e-stage")
    passed_only = {"Download the agent's output",
                   "Push agent-produced spec.md to the scratch repository (best-effort)"}
    # Spec 136, FR-007: a pass claim is validated whether or not this
    # attempt uploaded anything, so a claim with no artifact is refused.
    claim_only = "Validate the e2e agent's result"
    always_on = [n for n, _ in stage_steps if n not in passed_only and n != claim_only]
    for need in ("Require the scaffold job", "Require the agent job",
                 "Push the scaffolded candidate to the scratch repository"):
        assert need in always_on, "e2e-stage lost its step %r" % need
    step_scenario("e2e-stage, agent job failed: the scaffold is pushed, the agent's output "
                  "is not, and 'Require the agent job' runs", stage_steps,
                  {"needs.e2e-agent.outputs.passed": ""}, always_on)
    step_scenario("e2e-stage, agent passed: its output is pushed too", stage_steps,
                  {"needs.e2e-agent.outputs.passed": "true",
                   "needs.e2e-agent.outputs.output-uploaded": "true"},
                  always_on + sorted(passed_only) + [claim_only])
    # A re-run sees earlier attempts' artifacts under the same name: when
    # this attempt's bundle or upload failed, an earlier attempt's output
    # must not be pushed as this one's (code review pass 5 of #1433).
    step_scenario("e2e-stage, agent passed but this attempt uploaded no output: "
                  "nothing is downloaded or pushed", stage_steps,
                  {"needs.e2e-agent.outputs.passed": "true",
                   "needs.e2e-agent.outputs.output-uploaded": "false"},
                  always_on + [claim_only])
    prep_first = load_step_ifs(STAGE, "prepare")[0]
    step_scenario("prepare's first step is 'Require the candidate job', ungated",
                  [prep_first], {}, ["Require the candidate job"])

    # ---- e2e-stage / verify gating (US3/US4, T027) ----------------------
    scenario("e2e-stage runs for a minor bump (contract's e2e-stage job)", ifs, {
        "needs.prepare.result": "success", "needs.prepare.outputs.release-type": "minor",
    }, {"e2e-stage": True})

    scenario("e2e-stage runs for a major bump", ifs, {
        "needs.prepare.result": "success", "needs.prepare.outputs.release-type": "major",
    }, {"e2e-stage": True})

    scenario("e2e-stage does NOT run for a patch bump (Scenario 8, Edge Case)", ifs, {
        "needs.prepare.result": "success", "needs.prepare.outputs.release-type": "patch",
    }, {"e2e-stage": False})

    # T004's always(): verify must still run — and read needs.e2e-stage.* —
    # even when e2e-stage itself failed or timed out, as long as prepare
    # succeeded. Without always(), GitHub's implicit "skip if any needed
    # job did not succeed" would skip verify here, silently dropping the
    # combine step's fourth gating check.
    scenario("verify still runs when e2e-stage fails, as long as prepare succeeded (T004)", ifs, {
        "needs.prepare.result": "success", "needs.e2e-stage.result": "failure",
    }, {"verify": True})

    scenario("verify does not run when prepare itself did not succeed", ifs, {
        "needs.prepare.result": "failure", "needs.e2e-stage.result": "skipped",
    }, {"verify": False})

    # ---- the scratch-repository lifecycle jobs must NOT come back --------
    # There is no issue-closed job and no reap-scratch-repos job: the scratch
    # repository is pre-created and never deleted by this feature, because a
    # GitHub App installation token cannot create a repository on a user
    # account, and the Administration rights that would let it delete one
    # would also let every stage in this pipeline delete THIS repository.
    # Asserted structurally — a re-added job would otherwise sit here
    # ungated and unnoticed until it ran.
    wrap_doc = yaml.safe_load(open(WRAP, encoding="utf-8"))
    trigger_expr = str(wrap_doc["jobs"]["auto-update-spec-kit"]["with"]["trigger"])
    # YAML 1.1 (what safe_load implements) resolves the bare key `on` to the
    # boolean True, so the trigger block is NOT under the string "on".
    wrap_on = wrap_doc.get("on", wrap_doc.get(True)) or {}
    print("\n--- no repository-lifecycle jobs, no issues trigger ---")
    global PASS, FAIL
    for job in ("issue-closed", "reap-scratch-repos"):
        if job not in ifs:
            PASS += 1
            print("    ok   no %s job" % job)
        else:
            FAIL += 1
            FAILED.append("job %s is back" % job)
            print("    FAIL %s job is back: if: %s" % (job, ifs[job]))
    if "issues" not in wrap_on:
        PASS += 1
        print("    ok   wrapper does not subscribe to the issues event")
    else:
        FAIL += 1
        FAILED.append("wrapper on.issues")
        print("    FAIL wrapper still subscribes to issues: %r" % (wrap_on["issues"],))
    if "issue-closed" not in trigger_expr:
        PASS += 1
        print("    ok   trigger expression resolves no issue-closed arm")
    else:
        FAIL += 1
        FAILED.append("wrapper trigger: issue-closed arm")
        print("    FAIL trigger expression still has an issue-closed arm:\n         %s"
              % re.sub(r"\s+", " ", trigger_expr))

    # ---- act's four arms, at step level --------------------------------
    act = load_step_ifs(STAGE, "act")
    print("\nact step gates (verbatim from the workflow):")
    for name, expr in act:
        print("  %-48s if: %s" % (name[:48], re.sub(r"\s+", " ", expr) or "(none)"))

    act_steps(act, {
        "needs.health-check.outputs.pinned-ok": "true",
        "needs.prepare.result": "failure", "needs.verify.result": "skipped",
        "needs.verify.outputs.passed": "",
        "steps.apply-failed-label-prepare.outcome": "success",
    }, "prepare failed")

    act_steps(act, {
        "needs.health-check.outputs.pinned-ok": "true",
        "needs.prepare.result": "success", "needs.verify.result": "success",
        "needs.verify.outputs.passed": "false",
        "steps.apply-failed-label.outcome": "success",
    }, "verify failed")

    act_steps(act, {
        "needs.health-check.outputs.pinned-ok": "true",
        "needs.prepare.result": "success", "needs.verify.result": "success",
        "needs.verify.outputs.passed": "true",
        "steps.verify-diagnostics.outputs.verified": "true",
    }, "verify passed")

    # Spec 136, FR-003: a pass claim whose result envelope is refused takes
    # the failure arm exactly like a failed verdict.
    act_steps(act, {
        "needs.health-check.outputs.pinned-ok": "true",
        "needs.prepare.result": "success", "needs.verify.result": "success",
        "needs.verify.outputs.passed": "true",
        "steps.verify-diagnostics.outputs.verified": "false",
        "steps.apply-failed-label.outcome": "success",
    }, "verify failed")

    # 035-auto-update-pr-guard (US4, FR-015): the preflight step blocks —
    # "Open version-bump PR" must NOT run, and the decline steps must.
    act_steps(act, {
        "needs.health-check.outputs.pinned-ok": "true",
        "needs.prepare.result": "success", "needs.verify.result": "success",
        "needs.verify.outputs.passed": "true",
        "steps.verify-diagnostics.outputs.verified": "true",
        "steps.preflight.outputs.blocked": "true",
    }, "verify passed, preflight blocked")

    # health-check failure short-circuits the whole chain, so prepare is
    # skipped rather than successful — the rollback arm must not depend on
    # any prepare-derived state.
    act_steps(act, {
        "needs.health-check.outputs.pinned-ok": "false",
        "needs.prepare.result": "skipped", "needs.verify.result": "skipped",
        "needs.verify.outputs.passed": "",
    }, "rollback")

    # ---- #889: a failed label step still reaches the record step --------
    # The failure comment has already said "held" when the label step
    # runs. If that step fails, the record step must still run (and post
    # its not-recorded correction), so its `if:` needs a status function:
    # without one it gets the implicit success() and is skipped after any
    # failed step. When the label step never ran (an earlier step failed),
    # the record step stays skipped: no "held" comment was posted.
    print("\n--- #889: record step after its arm's label step ---")
    rec_if = dict(act)["Record the failed version in the tracking marker"]
    has_status = re.search(r"\b(always|cancelled|failure|success)\(\)", rec_if) is not None
    base = {"needs.health-check.outputs.pinned-ok": "true"}
    for label, ctx, earlier_failed, want in [
        ("verify arm, label step FAILED: record runs", dict(base, **{
            "needs.prepare.result": "success", "needs.verify.outputs.passed": "false",
            "steps.apply-failed-label.outcome": "failure"}), True, True),
        ("prepare arm, label step FAILED: record runs", dict(base, **{
            "needs.prepare.result": "failure", "needs.verify.outputs.passed": "",
            "steps.apply-failed-label-prepare.outcome": "failure"}), True, True),
        ("verify arm, label step SKIPPED (comment failed): record skipped", dict(base, **{
            "needs.prepare.result": "success", "needs.verify.outputs.passed": "false",
            "steps.apply-failed-label.outcome": "skipped",
            "steps.apply-failed-label-prepare.outcome": "skipped"}), True, False),
        ("prepare arm, label step SKIPPED (comment failed): record skipped", dict(base, **{
            "needs.prepare.result": "failure", "needs.verify.outputs.passed": "",
            "steps.apply-failed-label.outcome": "skipped",
            "steps.apply-failed-label-prepare.outcome": "skipped"}), True, False),
    ]:
        got = (has_status or not earlier_failed) and evaluate(rec_if, ctx)
        if got == want:
            PASS += 1
            print("    ok   %s" % label)
        else:
            FAIL += 1
            FAILED.append("#889 record-step gating: %s" % label)
            print("    FAIL %s (runs=%s)\n         if: %s" % (label, got, re.sub(r"\s+", " ", rec_if)))

    # ---- wrapper pause kill-switch -------------------------------------
    # (PASS/FAIL are already declared global above, at the first assignment
    # in this function — a second declaration after them is a SyntaxError.)
    print("\n--- wrapper pause kill-switch ---")
    for val, want in [("true", False), ("false", True), ("", True)]:
        got = evaluate(wrap["auto-update-spec-kit"],
                       {"vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED": val,
                        "github.event_name": "schedule"})
        if got == want:
            PASS += 1
            print("    ok   PAUSED=%-6r runs=%s" % (val, got))
        else:
            FAIL += 1
            FAILED.append("pause=%r" % val)
            print("    FAIL PAUSED=%r runs=%s expected %s" % (val, got, want))

    # ---- wrapper issue_comment pre-filter --------------------------------
    # Only a maintainer's (OWNER/MEMBER/COLLABORATOR) non-bot comment on a
    # non-PR, Bot-authored issue carrying the tracking label starts the
    # stage; every other trigger passes untouched. Before this filter every
    # comment in the repository started the stage and paid
    # verify-image-prerequisites' minute to find nothing to do. A body
    # marker alone no longer admits a comment (owner decision 2026-11-25,
    # #890): anyone can open an issue carrying one.
    print("\n--- wrapper issue_comment pre-filter ---")
    LABELLED = ["auto-update:tracking", "enhancement"]
    PLAIN = "Settle tracking for the next Spec Kit candidate."
    MARKED = PLAIN + "\n<!-- wing-commander-auto-update-spec-kit: candidate=1.0.8 observed=1 -->"

    def comment(assoc="OWNER", commenter="User", author="Bot", labels=LABELLED,
                body=PLAIN, pr=""):
        return {"github.event_name": "issue_comment", "github.event.issue.pull_request": pr,
                "github.event.comment.user.type": commenter,
                "github.event.comment.author_association": assoc,
                "github.event.issue.user.type": author,
                "github.event.issue.labels.*.name": labels, "github.event.issue.body": body}

    cases = [
        ("OWNER on the App's labelled issue", comment(), True),
        ("MEMBER on the App's labelled issue", comment(assoc="MEMBER"), True),
        ("COLLABORATOR on the App's labelled issue", comment(assoc="COLLABORATOR"), True),
        ("NONE on the App's labelled issue", comment(assoc="NONE"), False),
        ("CONTRIBUTOR on the App's labelled issue", comment(assoc="CONTRIBUTOR"), False),
        ("FIRST_TIMER on the App's labelled issue", comment(assoc="FIRST_TIME_CONTRIBUTOR"), False),
        ("maintainer on a human-authored labelled issue", comment(author="User", body=MARKED), False),
        ("bot on labelled issue", comment(commenter="Bot"), False),
        ("human on unlabelled issue", comment(labels=["spec:foo"]), False),
        ("maintainer on unlabelled issue carrying the marker",
         comment(labels=["spec:foo"], body=MARKED), False),
        ("NONE on a human-opened issue carrying the marker",
         comment(assoc="NONE", author="User", labels=["spec:foo"], body=MARKED), False),
        ("bot on marker-bearing unlabelled issue",
         comment(commenter="Bot", labels=["spec:foo"], body=MARKED), False),
        ("human on a PR", comment(pr="https://x/pull/1"), False),
        ("pull_request (merge) passes untouched",
         {"github.event_name": "pull_request"}, True),
        ("workflow_dispatch passes untouched",
         {"github.event_name": "workflow_dispatch"}, True),
    ]
    for label, ctx, want in cases:
        ctx = dict(ctx, **{"vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED": ""})
        got = evaluate(wrap["auto-update-spec-kit"], ctx)
        if got == want:
            PASS += 1
            print("    ok   %-40s runs=%s" % (label, got))
        else:
            FAIL += 1
            FAILED.append("pre-filter: %s" % label)
            print("    FAIL %-40s runs=%s expected %s" % (label, got, want))

    # ---- the tracking label has one value in both stage reads -----------
    # comment-reply's guard declares its own TRACKING_LABEL env beside
    # settle's (the label's one home); the two must never drift.
    print("\n--- tracking label: comment-reply guard matches settle ---")
    stage_doc = yaml.safe_load(open(STAGE, encoding="utf-8"))

    def step_env(job, step_id, key):
        for st in stage_doc["jobs"][job]["steps"]:
            if st.get("id") == step_id:
                return (st.get("env") or {}).get(key)
        return None

    settle_label = step_env("settle", "state", "TRACKING_LABEL")
    guard_label = step_env("comment-reply", "guard", "TRACKING_LABEL")
    if settle_label and settle_label == guard_label:
        PASS += 1
        print("    ok   both read %r" % settle_label)
    else:
        FAIL += 1
        FAILED.append("tracking label drift")
        print("    FAIL settle=%r comment-reply guard=%r" % (settle_label, guard_label))

    # ---- the candidate refusal tells the maintainer how to unstick it ----
    # A refused issue still carries awaiting-decision=true, which settle
    # leaves untouched on every later run, so nothing clears it but a human
    # closing it. The refusal must say so rather than promise the next run.
    print("\n--- comment-reply refusal: tells the maintainer to close the issue ---")
    refuse = [st for st in stage_doc["jobs"]["comment-reply"]["steps"]
              if (st.get("if") or "").strip() == "steps.guard.outputs.refused == 'true'"]
    refuse_body = ((refuse[0].get("with") or {}).get("body") or "") if len(refuse) == 1 else ""
    if "close it" in refuse_body and "opens a fresh tracking issue" in refuse_body:
        PASS += 1
        print("    ok   the refusal says to close the issue")
    else:
        FAIL += 1
        FAILED.append("refusal does not say to close the stranded issue")
        print("    FAIL refusal body: %r" % refuse_body)

    # ---- act's failure comments say the version is now held (#889) ----
    # settle holds the version act recorded as `failed=` while it is the
    # latest release and the issue carries auto-update:failed, and posts
    # nothing while it does, so the failure comment act posts is the issue's
    # only record of the hold and of how to release it (SC-004: the outcome
    # from the lifecycle issue alone). Settle never removes the label, so the
    # comment must not say a newer release goes ahead "without it".
    print("\n--- act failure comments: say the version is held until the label is removed ---")
    act_by_name = {st.get("name"): st for st in stage_doc["jobs"]["act"]["steps"]}
    for name in ("Comment verification failure on the issue",
                 "Comment the prepare failure on the issue"):
        body = str(((act_by_name.get(name) or {}).get("with") or {}).get("body") or "")
        flat = " ".join(body.split())
        if ("hold this version while it is the latest release" in flat
                and "`auto-update:failed` label is removed" in flat
                and "Remove the label to retry this version" in flat
                and "newer upstream release is not held" in flat
                and "label stays on this issue until a maintainer removes it" in flat
                and "without it" not in flat):
            PASS += 1
            print("    ok   %s" % name)
        else:
            FAIL += 1
            FAILED.append("act failure comment omits the hold: %s" % name)
            print("    FAIL %s body: %r" % (name, body[-300:]))

    # ---- the live contract shows the wrapper and the reply model as run ----
    # specs/027's contract is live (contracts are fixed like code): its
    # Trigger contract block must parse to the wrapper's own `on:` and
    # `jobs:`, and its comment-reply step 3 must name the model the
    # "Interpret the maintainer's reply" step runs. Both drifted once (#889).
    print("\n--- contract: wrapper block and reply model match the workflows ---")
    c_text = open(CONTRACT, encoding="utf-8").read()
    for label, ok, detail in contract_checks(c_text, stage_doc):
        if ok:
            PASS += 1
            print("    ok   %s" % label)
        else:
            FAIL += 1
            FAILED.append("contract drift: %s" % label)
            print("    FAIL %s: %s" % (label, detail))
    arch_text = open(ARCHITECTURE, encoding="utf-8").read()
    for label, ok, detail in binding_checks(arch_text, stage_doc, "architecture.md"):
        if ok:
            PASS += 1
            print("    ok   %s" % label)
        else:
            FAIL += 1
            FAILED.append("architecture.md drift: %s" % label)
            print("    FAIL %s: %s" % (label, detail))
    for label, mutate in (
            ("a contract saying verify keeps its environment: binding",
             lambda t: t + "\n`verify` keeps its `environment:` binding.\n"),
            ("a contract wrapper `if:` with only the pause check",
             lambda t: t.replace("vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED != 'true' &&",
                                 "vars.WING_COMMANDER_AUTO_UPDATE_SPEC_KIT_PAUSED != 'true'", 1)),
            ("a contract naming the retired reply model",
             lambda t: t.replace("3. `claude-haiku-5-5`", "3. `claude-haiku-4-5`", 1))):
        mutated = mutate(c_text)
        if mutated != c_text and not all(ok for _, ok, _ in contract_checks(mutated, stage_doc)):
            PASS += 1
            print("    ok   (expected) caught: %s" % label)
        else:
            FAIL += 1
            FAILED.append("contract check missed: %s" % label)
            print("    FAIL not caught: %s" % label)

    # ---- re-run safety of the candidate pipeline's uploads ----------------
    # "Re-run all jobs" keeps the run id and upload-artifact v4+ refuses a
    # name that already exists in it (see pr-conversation.yml), so every
    # upload in the jobs from prepare-candidate to verify carries
    # `overwrite: true`: a refused upload fails prepare (act then holds the
    # version) or skips e2e-agent's read-back.
    print("\n--- candidate pipeline uploads survive a re-run ---")
    for job in ("prepare-candidate", "prepare", "e2e-scaffold", "e2e-agent",
                "e2e-stage", "verify"):
        for step in stage_doc["jobs"][job].get("steps") or []:
            if not str(step.get("uses", "")).startswith("actions/upload-artifact@"):
                continue
            label = "%s / %s" % (job, step.get("name"))
            if (step.get("with") or {}).get("overwrite") is True:
                PASS += 1
                print("    ok   %s has overwrite: true" % label)
            else:
                FAIL += 1
                FAILED.append("upload without overwrite: %s" % label)
                print("    FAIL %s has no overwrite: true" % label)

    print("\n==================== T7 job gating ====================")
    print("passed: %d   failed: %d" % (PASS, FAIL))
    for f in FAILED:
        print("  failing: %s" % f)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())

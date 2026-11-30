#!/usr/bin/env python3
"""Gate 167 -- finalize and the review gate wait on buildable tasks (specs/123 FR-010).

Drives `finalize-wait/` fixtures (a `<name>.tasks.md` plus a `<name>.expected`
of `key=value` lines) through count-tasks-checkboxes.sh, derives the
refuse/proceed decision the two consumers make (refuse iff the buildable
unchecked count is above zero), and checks that finalize.yml and
lifecycle-review-gate.yml read the shared counter -- no second counter.

Drives `review-gate-skip/` fixtures through lifecycle-review-gate.yml's own
skip block, extracted verbatim from the workflow and run in bash against a
throwaway repo whose `refs/remotes/origin/spec/999-x` holds the fixture's
tasks.md (none when the fixture has no `.tasks.md`: an unreadable count
must not skip the PR). `<name>.expected` pins `skip=true|false`, and
`summary-has=<text>` pins a line the block must write to the step summary
(an unreadable count is logged, never skipped silently: #889).
"""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
spec = importlib.util.spec_from_file_location(
    "vbc", os.path.join(HERE, "verify-buildable-classification.py"))
vbc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vbc)


def check_fixtures(failures):
    d = os.path.join(vbc.FIXTURES, "finalize-wait")
    names = sorted(f[: -len(".tasks.md")] for f in os.listdir(d) if f.endswith(".tasks.md"))
    if not names:
        failures.append("no finalize-wait fixtures found")
    for name in names:
        proc = vbc.run_counter(open(os.path.join(d, name + ".tasks.md")).read())
        if proc.returncode != 0:
            failures.append(f"{name}: counter exited {proc.returncode}")
            continue
        got = vbc.parse_outputs(proc.stdout)
        n = got.get("buildable-unchecked-count", "")
        got["refuse"] = "true" if n.isdigit() and int(n) > 0 else "false"
        for line in open(os.path.join(d, name + ".expected")).read().splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                if got.get(k) != v:
                    failures.append(f"finalize-wait/{name}: {k} expected {v!r}, got {got.get(k)!r}")


SKIP_BLOCK_RE = re.compile(
    r"^( *)if buildable_out=\"\$\(bash \.wc-pristine-repo/\.github/actions/_shared/"
    r"count-tasks-checkboxes\.sh .*?^\1fi$", re.S | re.M)


REVIEW_GATE = os.path.join(ROOT, ".github", "workflows", "lifecycle-review-gate.yml")
SKIP_BLOCK_STEP = "Fetch open PRs and select the next lifecycle review candidate"


def review_gate_skip_block():
    gate = open(REVIEW_GATE).read()
    m = SKIP_BLOCK_RE.search(gate)
    return m.group(0) if m else None


def run_skip_block(script, workdir, env):
    """Run `script` under the shell the runner gives the skip block's step
    (`bash -e`, via wc_shell_harness.run_step); a bare `bash -c` has no
    errexit, so a command failing mid-block passed here that fails on the
    runner (#889, found by the code review of #1378)."""
    import wc_shell_harness as harness
    return harness.run_step(
        harness.resolve_bash(), script, workdir, env, workdir,
        shell=harness.step_shell(REVIEW_GATE, SKIP_BLOCK_STEP))


def check_skip_block_errexit(failures):
    """The harness runs with errexit, as the runner does: a command that
    fails ahead of the block stops it before it can print `selected`."""
    with tempfile.TemporaryDirectory() as tmp:
        rc, output, _o, _s = run_skip_block("false\necho selected\n", tmp, dict(os.environ))
    if rc == 0 or "selected" in output.split():
        failures.append("review-gate-skip: the harness ignored a failing command "
                        f"(rc={rc}); it does not run the block under the runner's errexit shell")


def check_review_gate_skip(failures):
    block = review_gate_skip_block()
    if block is None:
        failures.append("lifecycle-review-gate.yml lost its buildable-task skip block "
                        "(if buildable_out=\"$(bash .wc-pristine-repo/.../count-tasks-checkboxes.sh ...) ... fi)")
        return
    d = os.path.join(vbc.FIXTURES, "review-gate-skip")
    if not os.path.isdir(d):
        failures.append("review-gate-skip fixture directory missing")
        return
    names = sorted(f[: -len(".expected")] for f in os.listdir(d) if f.endswith(".expected"))
    if not names:
        failures.append("no review-gate-skip fixtures found")
    script = ("set -uo pipefail\nfor _ in once; do\n" + block +
              "\necho selected\ndone\n")
    for name in names:
        expected = {}
        env = dict(os.environ, head_ref="spec/999-x", slug="999-x", number="1")
        env.pop("GATE_SUITE_READY", None)
        for line in open(os.path.join(d, name + ".expected")).read().splitlines():
            if line.startswith("env:") and "=" in line:
                k, v = line[4:].split("=", 1)
                env[k] = v
            elif "=" in line:
                k, v = line.split("=", 1)
                expected[k] = v
        tasks = os.path.join(d, name + ".tasks.md")
        with tempfile.TemporaryDirectory() as tmp:
            summary = os.path.join(tmp, ".step-summary")
            env["GITHUB_STEP_SUMMARY"] = summary
            os.symlink(ROOT, os.path.join(tmp, ".wc-pristine-repo"))
            vbc.git(tmp, "init", "-q")
            if os.path.exists(tasks):
                os.makedirs(os.path.join(tmp, "specs", "999-x"))
                with open(os.path.join(tmp, "specs", "999-x", "tasks.md"), "w") as fh:
                    fh.write(open(tasks).read())
                meta = os.path.join(d, name + ".spec-meta.json")
                if os.path.exists(meta):
                    with open(os.path.join(tmp, "specs", "999-x", "spec-meta.json"), "w") as fh:
                        fh.write(open(meta).read())
                vbc.git(tmp, "add", "specs")
            vbc.git(tmp, "commit", "-q", "--allow-empty", "-m", "x")
            vbc.git(tmp, "update-ref", "refs/remotes/origin/spec/999-x", "HEAD")
            rc, output, _outputs, _summary = run_skip_block(script, tmp, env)
            summary_text = open(summary).read() if os.path.exists(summary) else ""
        if rc != 0:
            failures.append(f"review-gate-skip/{name}: skip block exited {rc}: {output.strip()}")
            continue
        got = {"skip": "false" if "selected" in output.split() else "true"}
        if "summary-has" in expected:
            want = expected["summary-has"]
            got["summary-has"] = want if want in summary_text else summary_text
        for k, v in expected.items():
            if got.get(k) != v:
                failures.append(f"review-gate-skip/{name}: {k} expected {v!r}, got {got.get(k)!r}")


def check_wiring(failures):
    wf = os.path.join(ROOT, ".github", "workflows")
    fin = open(os.path.join(wf, "finalize.yml")).read()
    if not re.search(r"steps\.checkbox-tip-finalize\.outputs\.buildable-unchecked-count", fin):
        failures.append("finalize.yml must read the composite's buildable-unchecked-count")
    if "Refuse to finalize while buildable tasks remain" not in fin:
        failures.append("finalize.yml lost its buildable-wait refusal step")
    # FR-015/FR-015a: the refusal is a clean hand-off, not a failure.
    m = re.search(r"id: buildable-wait\n.*?(?=\n      - name:)", fin, re.S)
    step = m.group(0) if m else ""
    if re.search(r"^\s*exit 1\s*$", step, re.M):
        failures.append("finalize.yml buildable-wait refusal must not end with a bare `exit 1`")
    for needle in ("WC_BUILDABLE_REFUSED=true", "reason="):
        if needle not in step:
            failures.append(f"finalize.yml buildable-wait refusal missing {needle!r}")
    # Single home: the hand-off lives in the shared helper, not inline.
    code = "\n".join(l for l in step.splitlines() if not l.lstrip().startswith("#"))
    for needle in ("stage:stalled", '.stage = "stalled"', "gh issue comment", "git push"):
        if needle in code:
            failures.append(f"finalize.yml buildable-wait step holds an inline copy of the stalled hand-off ({needle!r})")
    if "wing-commander-stalled-handoff" not in fin:
        failures.append("finalize.yml must call the wing-commander-stalled-handoff composite")
    check_handoff_composite(failures)
    if "steps.buildable-wait.outputs.reason" not in fin:
        failures.append("finalize.yml refusal-reason output must include the buildable-wait reason")
    for sid in ("title", "pr", "verify-pr", "flip-label", "announce-summary",
                "announce-pr", "commit-metadata", "remaining"):
        m2 = re.search(r"id: %s\n\s+if: ([^\n]*)" % re.escape(sid), fin)
        if not m2 or "env.WC_BUILDABLE_REFUSED != 'true'" not in m2.group(1):
            failures.append(f"finalize.yml step {sid} must be gated on the buildable-wait refusal")
    imp = open(os.path.join(wf, "implement.yml")).read()
    if "buildable item(s) remain, so $NEXT_WORKFLOW was not dispatched" not in imp:
        failures.append("implement.yml post_handoff_remaining_work must skip the finalize dispatch while buildable tasks remain")
    # FR-015a: the skip branch ends in stalled through the shared helper and
    # never promises finalization.
    m3 = re.search(r"skip_finalize=false\n.*?return 0\n", imp, re.S)
    skip = m3.group(0) if m3 else ""
    if not skip or "WC_STALLED_HANDOFF=true" not in skip:
        failures.append("implement.yml skip branch must request the stalled hand-off (WC_STALLED_HANDOFF=true)")
    if "the final PR will carry this remaining work" in skip.split('else\n', 1)[0]:
        failures.append("implement.yml skip branch must not promise finalization")
    if "wing-commander-stalled-handoff" not in imp or "env.WC_STALLED_HANDOFF == 'true'" not in imp:
        failures.append("implement.yml must call wing-commander-stalled-handoff when the skip branch fires")
    if re.search(r'"\$closing"', imp) is None or "the lifecycle is **stalled**" not in imp:
        failures.append("implement.yml skip-branch comment must say the lifecycle is stalled")
    gate = open(os.path.join(wf, "lifecycle-review-gate.yml")).read()
    if "_shared/count-tasks-checkboxes.sh" not in gate or "buildable-unchecked-count" not in gate:
        failures.append("lifecycle-review-gate.yml select must read the shared counter's buildable-unchecked-count")
    for name, text in (("finalize.yml", fin), ("lifecycle-review-gate.yml", gate)):
        if re.search(r"grep[^\n]*-c[^\n]*\[ \]", text):
            failures.append(f"{name} holds a second unchecked-task counter")


HANDOFF = os.path.join(ROOT, ".github", "actions", "wing-commander-stalled-handoff", "action.yml")


def check_handoff_composite(failures, path=HANDOFF):
    """The hand-off's one home: the composite's own steps, in order -- the
    spec-meta commit and push, then the label, then the marker comment --
    each a separate step with no if:/continue-on-error, so a failure skips
    the rest. No `_shared/` script may hold it: Gate 12 cannot resolve the
    token of a gh call inside one."""
    import yaml
    act = yaml.safe_load(open(path)) or {}
    steps = [st or {} for st in ((act.get("runs") or {}).get("steps") or [])]
    # Sourcing _shared/git-push-hardening.sh before the push is required
    # (Gate 150); running a _shared script or composite is the hand-off
    # moving out of this file again.
    if any(re.search(r"\bbash\b[^\n]*_shared/", str(st.get("run", ""))) or "_shared/" in str(st.get("uses", ""))
           for st in steps):
        failures.append("wing-commander-stalled-handoff must hold the hand-off in its own steps, not a _shared/ script")

    def first(needle):
        return next((i for i, st in enumerate(steps) if needle in str(st.get("run", ""))), None)
    push, label, comment = first("git push || exit 1"), first("gh issue edit"), first("gh issue comment")
    if None in (push, label, comment) or not push < label < comment:
        failures.append("wing-commander-stalled-handoff must run the spec-meta push, the label and the comment "
                        f"as separate steps in that order (found push={push}, label={label}, comment={comment})")
    for i, st in enumerate(steps):
        if "if" in st or st.get("continue-on-error"):
            failures.append(f"wing-commander-stalled-handoff step {i} must not carry if:/continue-on-error "
                            "(a failure must skip every later write)")
    code = "\n".join(str(st.get("run", "")) for st in steps)
    for needle in ('.stage = "stalled"', "stage:stalled", "iteration=${NEXT_ITER}", "grep -qF"):
        if needle not in code:
            failures.append(f"wing-commander-stalled-handoff missing {needle!r}")


def check_refusal_paths(failures, fin_path=None):
    """#889: the refusal's job output and the re-review guard, EVALUATED.

    refusal-reason carries the buildable refusal only once its hand-off
    succeeded: a failed hand-off posted nothing, so the survivor `stalled`
    job (which runs only on an empty refusal-reason) must still report the
    red run. The re-review request must not run on the refusal path."""
    import yaml
    from wc_gha_expr import interpolate, evaluate_if
    fin_path = fin_path or os.path.join(ROOT, ".github", "workflows", "finalize.yml")
    doc = yaml.safe_load(open(fin_path)) or {}
    jobs = doc.get("jobs") or {}
    expr = ((jobs.get("finalize") or {}).get("outputs") or {}).get("refusal-reason", "")
    stalled_if = (jobs.get("stalled") or {}).get("if", "")
    reason = "buildable tasks remain (2 unchecked)"
    for outcome, want in (("success", reason), ("failure", ""), ("skipped", "")):
        ctx = {"steps.buildable-wait.outputs.reason": reason,
               "steps.buildable-handoff.outcome": outcome}
        got = interpolate(expr, ctx)
        if got != want:
            failures.append(f"finalize.yml refusal-reason with the hand-off {outcome}: "
                            f"expected {want!r}, got {got!r}")
        if outcome == "failure":
            sctx = {"needs.verify-image-prerequisites.result": "success", "cancelled()": False,
                    "needs.finalize.result": "failure", "needs.finalize.outputs.refusal-reason": got}
            if not evaluate_if(stalled_if, sctx):
                failures.append("finalize.yml: a failed buildable hand-off must still reach the stalled job")
    got = interpolate(expr, {"steps.preflight.outputs.reason": "no credential"})
    if got != "no credential":
        failures.append(f"finalize.yml refusal-reason lost the preflight reason (got {got!r})")
    steps = (jobs.get("finalize") or {}).get("steps") or []
    rr = next((st for st in steps if (st or {}).get("id") == "re-review"), None)
    if rr is None:
        failures.append("finalize.yml lost its re-review step")
        return
    base = {"steps.lifecycle-gate.outputs.is-open": "true", "steps.diff.outputs.pr-state": "open"}
    if evaluate_if(rr.get("if", ""), dict(base, **{"env.WC_BUILDABLE_REFUSED": "true"})):
        failures.append("finalize.yml re-review request must not run on the buildable-refusal path")
    if not evaluate_if(rr.get("if", ""), dict(base, **{"env.WC_BUILDABLE_REFUSED": ""})):
        failures.append("finalize.yml re-review request no longer runs on an open PR")


AGENT_USES_RE = re.compile(r"^anthropics/claude-code-action@")


def simulated_ctx(buildable):
    """The one state both simulated paths start from: a subfolder lifecycle
    (so the project-only steps are asked too) with an open PR and a diff,
    the agent's tools composed. Only the buildable count differs between
    the refused and the normal path (review pass 2 of PR #1407)."""
    return {"steps.lifecycle-gate.outputs.is-open": "true", "steps.diff.outputs.skip": "false",
            "steps.diff.outputs.pr-state": "open", "steps.project.outputs.project": "app",
            "steps.tool-args-finalize.outputs.allowed-tools": "Read",
            "steps.checkbox-tip-finalize.outcome": "success",
            "steps.checkbox-tip-finalize.outputs.buildable-unchecked-count": str(buildable),
            "always()": True, "cancelled()": False, "success()": True, "failure()": False}


def refusal_path_failures(steps):
    """#889 (bl-16b8607d): the refusal and its hand-off run straight after
    the count and BEFORE the summarize agent, and on the refusal path no
    step after the hand-off runs -- above all not the agent, which a refused
    finalize used to pay for. Simulated, not pattern-matched: each later
    step's own `if:` is EVALUATED (wc_gha_expr) against the refusal-path
    state, the steps before it resolved as they would have run."""
    from wc_gha_expr import evaluate_if
    failures = []
    ids = [(st or {}).get("id") for st in steps]
    agent = next((i for i, st in enumerate(steps)
                  if AGENT_USES_RE.match(str((st or {}).get("uses", "")))), None)
    try:
        count, wait, handoff = (ids.index(x) for x in
                                ("checkbox-tip-finalize", "buildable-wait", "buildable-handoff"))
    except ValueError as exc:
        return [f"finalize.yml lost a buildable-refusal step ({exc})"]
    if agent is None:
        return ["finalize.yml lost its summarize agent step"]
    if not count < wait < handoff < agent:
        failures.append("finalize.yml must count, refuse and hand off before the summarize agent step "
                        f"(found count={count}, refuse={wait}, hand-off={handoff}, agent={agent}): "
                        "a refusal after the agent still pays for an agent run")
    # The state a refused run is in: 2 buildable tasks unchecked at the tip.
    ctx = simulated_ctx(2)
    for i, st in enumerate(steps):
        sid = (st or {}).get("id")
        if i <= count:
            continue
        ran = evaluate_if(str((st or {}).get("if", "success()")), ctx)
        if sid:
            ctx[f"steps.{sid}.outcome"] = ctx[f"steps.{sid}.conclusion"] = "success" if ran else "skipped"
        if i == wait:
            if not ran:
                failures.append("finalize.yml buildable-wait refusal does not run on 2 buildable tasks")
                break
            ctx["env.WC_BUILDABLE_REFUSED"] = "true"
            ctx["steps.buildable-wait.outputs.reason"] = "buildable tasks remain (2 unchecked)"
        elif i == handoff:
            if not ran:
                failures.append("finalize.yml hand-off does not run on the buildable refusal")
        elif i > handoff and i > wait and ran:
            what = "the summarize agent" if i == agent else "a step after the hand-off"
            failures.append(f"finalize.yml runs {what} on the buildable-refusal path: "
                            f"{(st or {}).get('name', sid)!r} (if: {(st or {}).get('if', '')!r})")
    return failures


# The steps a finalize with NO buildable task left must still run: the
# refusal guards were added to these, and each `!= 'true'` must stay true
# while env.WC_BUILDABLE_REFUSED is unset (review pass 1 of PR #1407). Every
# other step whose `if:` reads env.WC_BUILDABLE_REFUSED is required too, so a
# guard added later is checked without editing this list (review pass 2).
NORMAL_PATH_STEPS = ("write-boundary-lookup", "pre-agent", "containment-hook", "summarize",
                     "remaining-work", "verify-agent-output", "body", "pr")


def normal_path_failures(steps):
    """The other side of refusal_path_failures: 0 buildable tasks at the
    tip, so the refusal and hand-off skip, env.WC_BUILDABLE_REFUSED is never
    written, and the agent, the PR body and the PR steps all run. EVALUATED
    the same way, so a guard that is false on an unset env var fails here."""
    from wc_gha_expr import evaluate_if
    failures = []
    ids = [(st or {}).get("id") for st in steps]
    missing = [x for x in NORMAL_PATH_STEPS + ("buildable-wait", "buildable-handoff") if x not in ids]
    if missing:
        return [f"finalize.yml lost a step the normal-path check reads: {', '.join(missing)}"]
    required = list(NORMAL_PATH_STEPS) + [
        sid for st in steps
        if (sid := (st or {}).get("id")) and sid not in NORMAL_PATH_STEPS + ("buildable-handoff",)
        and "WC_BUILDABLE_REFUSED" in str((st or {}).get("if", ""))]
    ctx = simulated_ctx(0)
    ran = {}
    for st in steps:
        sid = (st or {}).get("id")
        r = evaluate_if(str((st or {}).get("if", "success()")), ctx)
        if sid:
            ran[sid] = r
            ctx[f"steps.{sid}.outcome"] = ctx[f"steps.{sid}.conclusion"] = "success" if r else "skipped"
    for sid in ("buildable-wait", "buildable-handoff"):
        if ran.get(sid):
            failures.append(f"finalize.yml runs {sid} with 0 buildable tasks unchecked")
    for sid in required:
        if not ran.get(sid):
            st = steps[ids.index(sid)] or {}
            failures.append(f"finalize.yml skips {st.get('name', sid)!r} on a normal (unrefused) finalize "
                            f"(if: {st.get('if', '')!r})")
    return failures


def check_refusal_before_agent(failures, fin_path=None):
    import copy
    import yaml
    fin_path = fin_path or os.path.join(ROOT, ".github", "workflows", "finalize.yml")
    with open(fin_path) as fh:
        doc = yaml.safe_load(fh) or {}
    steps = list(((doc.get("jobs") or {}).get("finalize") or {}).get("steps") or [])
    failures.extend(refusal_path_failures(steps))
    failures.extend(normal_path_failures(steps))
    # The checks above must be able to fail: each mutation is a way the
    # refusal has been, or could be, put back behind the agent, or a
    # refusal guard that also skips the normal path.
    ids = [(st or {}).get("id") for st in steps]
    lost = sorted({"buildable-wait", "buildable-handoff", "summarize", "body", "title"} - set(ids))
    if lost:
        # A rename must not switch the mutants off without a word.
        failures.append(f"refusal-before-agent mutants cannot run: finalize.yml has no step id {', '.join(lost)}")
        return

    def moved_back(sts):
        sts = list(sts)
        pair = [sts.pop(ids.index("buildable-wait"))]
        pair.append(sts.pop([(x or {}).get("id") for x in sts].index("buildable-handoff")))
        at = [(x or {}).get("id") for x in sts].index("body") + 1
        return sts[:at] + pair + sts[at:]

    def unguarded(sid):
        def mutate(sts):
            sts = copy.deepcopy(sts)
            st = sts[ids.index(sid)]
            st["if"] = str(st.get("if", "")).replace(" && env.WC_BUILDABLE_REFUSED != 'true'", "")
            return sts
        return mutate

    def overguarded(sts):
        # A second refusal test that is false on an unset env var: the
        # agent still skips on a refusal, and every normal finalize would
        # skip it too.
        sts = copy.deepcopy(sts)
        st = sts[ids.index("summarize")]
        st["if"] = str(st.get("if", "")) + " && env.WC_BUILDABLE_REFUSED != ''"
        return sts

    def inverted_title(sts):
        # A step outside NORMAL_PATH_STEPS whose refusal guard is written so
        # it is false on an unset env var: the title (and with it the PR)
        # skips on every normal finalize (review pass 2 of PR #1407).
        sts = copy.deepcopy(sts)
        st = sts[ids.index("title")]
        st["if"] = str(st.get("if", "")).replace("env.WC_BUILDABLE_REFUSED != 'true'",
                                                 "env.WC_BUILDABLE_REFUSED == 'false'")
        return sts

    for label, mutate in (("the refusal and hand-off moved back after the PR body (the pre-#889 order)", moved_back),
                          ("the summarize agent step's refusal guard dropped", unguarded("summarize")),
                          ("the PR body step's refusal guard dropped", unguarded("body")),
                          ("the summarize agent step guarded so it skips an unrefused run", overguarded),
                          ("the title step's refusal guard false on an unset env var", inverted_title)):
        mutant = mutate(steps)
        if not (refusal_path_failures(mutant) + normal_path_failures(mutant)):
            failures.append(f"refusal-before-agent check passes a mutant: {label}")


def check_handoff_marker_long_history(failures, path=HANDOFF):
    """#889: the marker test survives a comment history longer than a pipe
    buffer. `printf | grep -qF` under pipefail reads the writer SIGPIPE'd by
    grep's early exit as "no marker" and posts a duplicate comment."""
    import yaml
    from wc_shell_harness import step_shell
    name = "Post the one hand-off comment"
    act = yaml.safe_load(open(path)) or {}
    st = next((s for s in (act.get("runs") or {}).get("steps") or [] if (s or {}).get("name") == name), None)
    if st is None:
        failures.append(f"wing-commander-stalled-handoff lost its {name!r} step")
        return
    with tempfile.TemporaryDirectory() as tmp:
        stub = os.path.join(tmp, "bin")
        os.makedirs(stub)
        filler = os.path.join(tmp, "filler")
        with open(filler, "w") as fh:
            fh.write("<!-- wing-commander-finalize-buildable-refusal iteration=3 -->\n")
            fh.write(("x" * 1023 + "\n") * 4096)
        posted = os.path.join(tmp, "posted")
        with open(os.path.join(stub, "gh"), "w") as fh:
            fh.write('#!/bin/bash\ncase "$1 $2" in\n'
                     f'  "issue view") cat "{filler}" ;;\n'
                     f'  "issue comment") touch "{posted}" ;;\n'
                     "esac\n")
        os.chmod(os.path.join(stub, "gh"), 0o755)
        script = os.path.join(tmp, "step.sh")
        with open(script, "w") as fh:
            fh.write(st["run"])
        body = os.path.join(tmp, "body.md")
        open(body, "w").write("prose\n")
        env = dict(os.environ, PATH=stub + os.pathsep + os.environ.get("PATH", ""),
                   GH_TOKEN="x", ISSUE="1", SPEC_DIR="specs/999-x", BODY_FILE=body,
                   MARKER_KIND="finalize-buildable-refusal", NEXT_ITER="3",
                   GITHUB_REPOSITORY="o/r", GITHUB_STEP_SUMMARY=os.devnull)
        argv = [a.replace("{0}", script) for a in step_shell(path, name)]
        proc = subprocess.run(argv, env=env, capture_output=True, text=True)
        if proc.returncode != 0 or os.path.exists(posted):
            failures.append("wing-commander-stalled-handoff re-posts its hand-off comment when the marker "
                            f"sits in a long comment history (rc={proc.returncode}, "
                            f"posted={os.path.exists(posted)})")


def check_watchdog_handoff(failures):
    """FR-015 hand-off (stage stalled + stalled label) yields no stage-mismatch."""
    fx = os.path.join(vbc.FIXTURES, "watchdog-handoff", "stalled-handoff.expected")
    if not os.path.exists(fx):
        failures.append("watchdog-handoff fixture missing")
        return
    state = dict(l.split("=", 1) for l in open(fx).read().splitlines() if "=" in l)
    wd = open(os.path.join(ROOT, ".github", "workflows", "watchdog.yml")).read()
    m = re.search(r'id: collect-spec-meta\n.*?(?=\n      - name:)', wd, re.S)
    body = m.group(0) if m else ""
    skips = ('"$META_STAGE" = "stalled"' in body and '"$STALLED_LABEL" = "true"' in body
             and "exit 0" in body.split('"$STALLED_LABEL" = "true"', 1)[-1][:400])
    if state.get("meta-stage") == "stalled" and state.get("stalled-label") == "true" and not skips:
        failures.append("watchdog collect-spec-meta must skip a stalled hand-off (stage stalled + label)")


def main():
    failures = []
    check_watchdog_handoff(failures)
    check_fixtures(failures)
    check_skip_block_errexit(failures)
    check_review_gate_skip(failures)
    check_wiring(failures)
    check_refusal_paths(failures)
    check_refusal_before_agent(failures)
    check_handoff_marker_long_history(failures)
    if failures:
        for f in failures:
            print(f"FAIL: {f}")
        return 1
    print("finalize buildable wait: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

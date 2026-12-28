#!/usr/bin/env python3
"""A turn-exhausted cycle is carried forward only with positive evidence.

WHY THIS EXISTS
---------------
"Read back cycle outcome" used to see only success/failure: a cycle that ran
out of its turn budget was indistinguishable from a genuine error, so it took
the escalated-redo path and then, if that redo also ran out of turns, got
marked stalled — cold-restarting real, already-pushed work instead of
continuing it. This feature adds a third classification, "truncated",
collapsed onto the existing `ok` boolean so every downstream gate (the retry
step's `steps.outcome.outputs.ok == 'false'`, the `stalled` job's
`needs.implement.outputs.final-ok == 'false'`) already stops firing for it
without an edit — but ONLY when the lifecycle record actually advanced AND
the branch shows real progress (spec.md R1's blocking risk: a naive flip
would hand an unbuilt feature to finalization as "converged" the moment a
run happened to be cut off before writing its converge: commit).

WHAT THIS CHECKS
----------------
Drives the SHIPPED `run:` blocks of "Read back cycle outcome", "Read back
retry outcome", "Consolidate final outcome", "Record truncated-cycle count",
"Resolve effective model tier (cycle)", "Report exhausted cycle
classification (cycle)"/"(retry)", and "Dispatch next step" (via
`find_step`, never a copy) against synthetic git history — a real repo with
a local bare remote, so the counter's commit/push path executes for real —
and a stubbed upstream verdict env var, proving: an
exhausted+advanced+progressed cycle carries forward (ok=true,
truncated=true) with convergence forced false WITHOUT ever running the
converge-commit scan (US1, US2), including when CYCLE_RESULT=success and
VERDICT=exhausted are reported together; an exhausted cycle with no progress
beyond its own lifecycle-record advance still escalates exactly as today
(US3); a truncated retry is classified by the identical rule against its OWN
base, never the primary attempt's (US4, FR-016); a cycle carried forward
from the escalation tier is read back by the NEXT cycle's effective-model
resolution, not merely printed in the lifecycle comment (Maintainer
Feedback: tier persistence, FR-007/FR-021); a truncated cycle's step
annotation is a green ::notice::, never the red ::error:: a genuine failure
still gets (Maintainer Feedback: annotation kind, FR-013/FR-015); the
consecutive-truncation counter increments and resets correctly and reports
an explicit "unknown" marker — never a stale or fabricated number — when its
own persist fails (US5, FR-011, Maintainer Feedback: persist-failure
handling); and the lifecycle issue report names truncation without ever
saying "failed" or showing an empty remaining-work block (US5,
FR-013/FR-014/FR-015); and a failed retry whose transcript shows the
escalation model never answered (modelUsage empty, zero cost — issue #231's
spend-limit stall) is reattributed to the primary tier in the consolidated
tier/reason, while a retry that really ran, a missing or result-less
transcript, and every ok=true carried-forward retry keep the escalation
tier untouched. That refusal probe is also driven end to end with the
SHIPPED wing-commander-agent-verdict step producing its input (#575): an
NDJSON transcript, or one carrying non-object records, yields exactly one
`refused` line with the right value, and with no normalised copy the probe
reads the raw file per document exactly as it did before.

A battery of mutations at the end reintroduces the forced-false rule, the
no-progress guard, either arm of the progress test, counting the
lifecycle-record advance itself as progress, widening truncation to ordinary
failures, swapping the priority of the VERDICT=='exhausted' /
CYCLE_RESULT=='success' (and RETRY_RESULT=='success') checks, and removing
the tier carry-over's read half — each independently must fail at least one
scenario the unmutated suite passes (FR-019) — plus a reflexive check that
Gate 30 itself is still wired into lint-workflows.yml (FR-020).

Usage: python3 .github/scripts/verify-truncated-cycle-carry-forward.py
Requires: bash, jq, git (all present on ubuntu-latest runners).
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_shell_harness import (ensure_jq, find_step, resolve_bash, run_step,
                              use_utf8_stdout)

STAGE = ".github/workflows/implement.yml"
LINT_WORKFLOW = ".github/workflows/lint-workflows.yml"
GATE_PREFIX = "Gate 30"
THIS_SCRIPT = ".github/scripts/verify-truncated-cycle-carry-forward.py"

# The author pattern implement.yml resolves from its own bot context; the
# harness pins the claude half, which is what its fixture commits use.
AGENT_AUTHOR_RE = r"claude\[bot\]|wing-commander-bot\[bot\]"
CYCLE_STEP = "Read back cycle outcome"
RETRY_STEP = "Read back retry outcome"
FINAL_STEP = "Consolidate final outcome"
COUNT_STEP = "Record truncated-cycle count"
# spec 095: the count's commit leaves through wing-commander-hardened-push
# (a uses: step, so its body -- _shared/hardened-push.sh -- is run here the
# way the composite runs it), and this step reports the count only once that
# push landed.
COUNT_REPORT_STEP = "Report the truncated-cycle count"
HARDENED_PUSH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "actions",
                             "_shared", "hardened-push.sh")
DISPATCH_STEP = "Dispatch next step"
EFFECTIVE_MODEL_STEP = "Resolve effective model tier (cycle)"
CYCLE_ANNOTATION_STEP = "Report exhausted cycle classification (cycle)"
RETRY_ANNOTATION_STEP = "Report exhausted cycle classification (retry)"
RETRY_VERDICT_STEP = "Compute agent run verdict (retry)"
RETRY_CONTEXT_STEP = "Write retry context"
VERDICT_ACTION = ".github/actions/wing-commander-agent-verdict/action.yml"
VERDICT_ACTION_STEP = "Classify agent run verdict"

SPEC_PREFIX = "spec/"
SLUG = "040-fixture"
SPEC_DIR = f"specs/{SLUG}"
ITERATION = "3"
PRIOR_ITERATION = "2"
PRIMARY_MODEL = "claude-sonnet-5"
ESCALATION_MODEL = "claude-opus-5"
# The escalation tier's ID before a model-default bump (#889).
BUMPED_FROM_MODEL = "claude-opus-4"
BOT_SLUG = "wing-commander-bot"

BASH = None


def sh(script, cwd):
    """Run a helper snippet through the same bash the steps get.

    The script file itself must live OUTSIDE `cwd` — `cwd` is usually the
    git working tree under test, and a helper script written inside it would
    be swept up by the next `git add -A`, polluting the very commit history
    Arm B's "any file outside $SPEC_DIR changed" test reads.
    """
    fd, path = tempfile.mkstemp(suffix=".sh")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(script)
        return subprocess.run([BASH, "-e", path.replace("\\", "/")], cwd=cwd,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _tasks_md(checked, unchecked):
    lines = [f"- [x] T{i:03d} done" for i in range(checked)]
    lines += [f"- [ ] T{i:03d} todo" for i in range(checked, checked + unchecked)]
    return "\n".join(lines) + "\n"


def write_file(repo, relpath, content):
    path = os.path.join(repo, relpath)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(content)


def git_commit(repo, message, author=None):
    author_arg = f" --author={json.dumps(author)}" if author else ""
    proc = sh(f"""cd '{repo}'
git add -A
git commit -q -m {json.dumps(message)}{author_arg}
""", repo)
    if proc.returncode != 0:
        sys.exit(f"::error::commit {message!r} failed: {proc.stdout}{proc.stderr}")


def git_push(repo, branch):
    proc = sh(f"cd '{repo}' && git push -q origin '{branch}'", repo)
    if proc.returncode != 0:
        sys.exit(f"::error::push of '{branch}' failed: {proc.stdout}{proc.stderr}")


def rev_parse(repo, rev="HEAD"):
    return sh(f"cd '{repo}' && git rev-parse {rev}", repo).stdout.strip()


READ_SPEC_META = ".github/actions/_shared/read-spec-meta.sh"
COUNT_TASKS_CHECKBOXES = ".github/actions/_shared/count-tasks-checkboxes.sh"


def checkbox_count_env(repo, ref):
    """Stand in for the wing-commander-tasks-checkbox-count composite calls
    that now precede each read-back (spec 059, research.md D2): run the
    REAL shared script against `ref`'s tasks.md in the workspace, returning
    (checked-count, unchecked-count) the way the composite's own outputs
    would. Only the two digit outputs are needed here — Gate 30's own
    subject is the ok/truncated classification, not the remaining-work
    text (that belongs to Gate 99)."""
    script = os.path.abspath(COUNT_TASKS_CHECKBOXES).replace("\\", "/")
    proc = sh(f"cd '{repo}' && bash '{script}' '{ref}' '{SPEC_DIR}/tasks.md'", repo)
    lines = proc.stdout.splitlines()
    checked = lines[0].split("=", 1)[1] if lines and "=" in lines[0] else "0"
    unchecked = lines[1].split("=", 1)[1] if len(lines) > 1 and "=" in lines[1] else "0"
    return checked, unchecked


def impl_count_env(repo, ref):
    """(impl-checked-count, impl-unchecked-count) from the same REAL shared
    script, as the read-backs' IMPL_* env takes them (specs/117)."""
    script = os.path.abspath(COUNT_TASKS_CHECKBOXES).replace("\\", "/")
    proc = sh(f"cd '{repo}' && bash '{script}' '{ref}' '{SPEC_DIR}/tasks.md'", repo)
    kv = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    return kv.get("impl-checked-count", "0"), kv.get("impl-unchecked-count", "0")


def read_spec_meta_env(repo):
    """Stand in for the `Read spec-meta.json from the spec branch` composite
    step that precedes each read-back (#340): run the REAL shared script
    against the workspace's remote, exactly as wing-commander-spec-meta
    does, and hand the read-back the env it now reads instead of its own
    `git show`. The read-back's classification is still exercised against a
    real branch; only the read moved."""
    script = os.path.abspath(READ_SPEC_META).replace("\\", "/")
    proc = sh(f"cd '{repo}' && bash '{script}' '{SPEC_PREFIX}' '{SLUG}' '{SPEC_DIR}'", repo)
    kv = dict(line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line)
    return {"META_IDENTITY_OK": kv.get("meta_identity_ok", ""),
            "META_STAGE": kv.get("meta_stage", ""),
            "META_ITERATION": kv.get("meta_iteration", "")}


def _meta(iteration, **extra):
    """A spec-meta.json body the shared read accepts: it must identify the
    directory it is read from (the self-identity check every reader now
    applies, #340)."""
    meta = {"stage": "implement", "iteration": int(iteration), "spec_dir": SPEC_DIR}
    meta.update(extra)
    return json.dumps(meta) + "\n"


def make_workspace(root, base_checked=0, base_unchecked=3,
                    prior_iteration=PRIOR_ITERATION):
    """A git repo + bare remote, seeded with one commit on the spec branch.

    Mirrors verify-stall-restart-runbook.py's make_workspace: a REAL bare
    remote so the counter step's commit/push path (research.md D5) executes
    for real rather than being asserted against a mocked git.
    """
    branch = f"{SPEC_PREFIX}{SLUG}"
    work = tempfile.mkdtemp(dir=root)
    remote = os.path.join(work, "remote.git")
    repo = os.path.join(work, "repo")
    setup = f"""
git init --bare -q -b main '{remote}'
git clone -q '{remote}' '{repo}'
cd '{repo}'
git config user.email 'claude[bot]@users.noreply.invalid'
git config user.name 'claude[bot]'
"""
    proc = sh(setup, work)
    if proc.returncode != 0:
        sys.exit(f"::error::harness could not build a git workspace: "
                 f"{proc.stdout}{proc.stderr}")
    write_file(repo, f"{SPEC_DIR}/tasks.md", _tasks_md(base_checked, base_unchecked))
    write_file(repo, f"{SPEC_DIR}/spec-meta.json", _meta(prior_iteration))
    write_file(repo, "README.md", "unrelated\n")
    git_commit(repo, "seed")
    git_push(repo, "main")
    proc = sh(f"cd '{repo}' && git checkout -q -b '{branch}'", repo)
    if proc.returncode != 0:
        sys.exit(f"::error::branching failed: {proc.stdout}{proc.stderr}")
    git_push(repo, branch)
    base_sha = rev_parse(repo)
    return work, repo, base_sha, branch


def build_scenario(root, *, tick_task=False, outside_file=False, advance=True,
                    converge=False, iteration=ITERATION, base_checked=0,
                    base_unchecked=3, prior_iteration=PRIOR_ITERATION,
                    outside_author=None, outside_revert=False,
                    import_main_commit=False, tick_standing=False):
    """One synthetic cycle's history on top of a fresh base commit."""
    work, repo, base_sha, branch = make_workspace(
        root, base_checked, base_unchecked, prior_iteration)
    checked, unchecked = base_checked, base_unchecked
    if tick_task:
        checked += 1
        unchecked = max(unchecked - 1, 0)
        write_file(repo, f"{SPEC_DIR}/tasks.md", _tasks_md(checked, unchecked))
        git_commit(repo, "implement: tick a task")
    if tick_standing:
        # A checked standing instruction: the raw checked count rises, the
        # implementation count does not (specs/117 FR-003).
        write_file(repo, f"{SPEC_DIR}/tasks.md",
                   _tasks_md(checked, unchecked) + "- [x] Keep the gates green\n")
        git_commit(repo, "implement: tick a standing instruction")
    if outside_file:
        write_file(repo, "src/feature.py", "feature\n")
        git_commit(repo, "implement: add feature file", author=outside_author)
    if outside_revert:
        # The add-then-revert shape: the endpoint diff is empty, but the
        # agent demonstrably did work - per-commit Arm B counts it (PR #258
        # review F3, judged acceptable and pinned here as intended).
        sh(f"cd '{repo}' && git rm -q src/feature.py", repo)
        git_commit(repo, "implement: revert feature file")
    if advance:
        write_file(repo, f"{SPEC_DIR}/spec-meta.json", _meta(iteration))
        git_commit(repo, "implement: advance lifecycle record")
    if converge:
        content = _tasks_md(checked, unchecked) + "\n## Convergence Phase\n- [ ] C001 leftover item\n"
        write_file(repo, f"{SPEC_DIR}/tasks.md", content)
        git_commit(repo, "converge: add convergence phase")
    git_push(repo, branch)
    if import_main_commit:
        # A mid-cycle auto-rebase: the default branch gains a bot-authored
        # commit (a squash merge of some pipeline PR), and the spec branch
        # is rebased onto it - main's commit becomes reachable from the
        # branch tip without the agent having done anything (PR #258
        # review F2).
        proc = sh(f"""cd '{repo}'
git checkout -q main
mkdir -p tools
printf 'tooling\n' > tools/setup.sh
git add -A
git commit -q -m "chore: pipeline PR squash" --author='wing-commander-bot[bot] <wc@bots.invalid>'
git push -q origin main
git checkout -q '{branch}'
git rebase -q main
git push -q -f origin '{branch}'
""", repo)
        if proc.returncode != 0:
            sys.exit(f"::error::rebase-import fixture failed: "
                     f"{proc.stdout}{proc.stderr}")
    return work, repo, base_sha, branch


def decide_env(checked_base, checked_tip, unchecked_tip):
    """The env the read-back steps now take from the blocker composite and the
    classified counts (specs/117), the counts from impl_count_env. No
    blocker was written."""
    return {"IMPL_CHECKED_BASE": checked_base, "IMPL_CHECKED_TIP": checked_tip,
            "IMPL_UNCHECKED_TIP": unchecked_tip, "MAX_ITERATIONS": "5",
            "BLOCKER_VALID": "false", "BLOCKER_TEXT": "",
            "DECIDE_SCRIPT": os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "..", "actions",
                "_shared", "decide-implement-outcome.sh")}


# #999: a loaded runner can deliver `git log`'s per-commit writes slowly
# enough that a reader which stops at the first line has already exited
# before the second write. This shim paces `git log` output, so the race is
# deterministic rather than load-dependent.
PACED_GIT = """#!/usr/bin/env bash
for a in "$@"; do
  case "$a" in
    log) "%(git)s" "$@" | while IFS= read -r l; do printf '%%s\\n' "$l"; sleep 0.3; done
         # The writer's own status: 141 when its reader went away first,
         # as real git reports after SIGPIPE.
         st=("${PIPESTATUS[@]}"); [ "${st[1]}" -ne 0 ] && exit "${st[1]}"; exit "${st[0]}";;
    -*) ;;
    *) break;;
  esac
done
exec "%(git)s" "$@"
"""


def render_paced_git(real_git):
    # Forward slashes, as stub_jq in verify-gate-19.py does: bash execs a
    # command with no '/' in it by PATH lookup, so Git for Windows'
    # `C:\Program Files\Git\cmd\git.EXE` would not resolve inside the shim.
    return PACED_GIT % {"git": real_git.replace("\\", "/")}


def paced_git_env(work_root):
    bindir = tempfile.mkdtemp(dir=work_root)
    path = os.path.join(bindir, "git")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_paced_git(shutil.which("git")))
    os.chmod(path, 0o755)
    return {"PATH": bindir + os.pathsep + os.environ["PATH"]}


def run_cycle_step(steps, repo, base_sha, *, verdict, cycle_result,
                    iteration=ITERATION, paced_git=False):
    runner_temp = tempfile.mkdtemp(dir=os.path.dirname(repo))
    checked_base, _ = checkbox_count_env(repo, base_sha)
    checked_tip, unchecked_tip = checkbox_count_env(repo, f"origin/{SPEC_PREFIX}{SLUG}")
    env = {"SLUG": SLUG, "SPEC_DIR": SPEC_DIR, "ITERATION": str(iteration),
           "BASE_SHA": base_sha, "CYCLE_RESULT": cycle_result,
           "VERDICT": verdict, "SPEC_PREFIX": SPEC_PREFIX,
           "AGENT_AUTHOR_RE": AGENT_AUTHOR_RE,
           "DEFAULT_BRANCH": "main",
           "CHECKED_BASE": checked_base, "CHECKED_TIP": checked_tip,
           "UNCHECKED_TIP": unchecked_tip}
    env.update(read_spec_meta_env(repo))
    env.update(decide_env(*impl_count_env(repo, base_sha)[:1],
                          *impl_count_env(repo, f"origin/{SPEC_PREFIX}{SLUG}")))
    if paced_git:
        env.update(paced_git_env(os.path.dirname(repo)))
    return run_step(BASH, steps[CYCLE_STEP], repo, env, runner_temp)


def run_retry_step(steps, repo, base_sha, *, verdict, retry_result,
                    iteration=ITERATION, paced_git=False):
    runner_temp = tempfile.mkdtemp(dir=os.path.dirname(repo))
    checked_base, _ = checkbox_count_env(repo, base_sha)
    checked_tip, unchecked_tip = checkbox_count_env(repo, f"origin/{SPEC_PREFIX}{SLUG}")
    env = {"SLUG": SLUG, "SPEC_DIR": SPEC_DIR, "ITERATION": str(iteration),
           "BASE_SHA": base_sha, "RETRY_RESULT": retry_result,
           "VERDICT": verdict, "ESCALATION_MODEL": ESCALATION_MODEL,
           "SPEC_PREFIX": SPEC_PREFIX,
           "AGENT_AUTHOR_RE": AGENT_AUTHOR_RE,
           "DEFAULT_BRANCH": "main",
           "CHECKED_BASE": checked_base, "CHECKED_TIP": checked_tip,
           "UNCHECKED_TIP": unchecked_tip}
    env.update(read_spec_meta_env(repo))
    env.update(decide_env(*impl_count_env(repo, base_sha)[:1],
                          *impl_count_env(repo, f"origin/{SPEC_PREFIX}{SLUG}")))
    if paced_git:
        env.update(paced_git_env(os.path.dirname(repo)))
    return run_step(BASH, steps[RETRY_STEP], repo, env, runner_temp)


LAST_FINAL_RUNNER_TEMP = None


def run_final_step(steps, env_overrides, root, transcript=None,
                   verdict_run=None, normalised=""):
    """`verdict_run`, when given, is the shipped agent-verdict composite's
    `run:` text: it runs first, against the same transcript and
    RUNNER_TEMP, with keep-normalised-transcript 'true' -- as "Compute
    agent run verdict (retry)" does -- and its normalised-transcript
    output goes to the shipped "Write retry context" step, whose artifact
    implement-finish unpacks into implement-retry/ (spec 145). Without it
    that step is given no copy, standing in for a verdict step that never
    ran. `normalised`, when given, is handed to that step instead."""
    global LAST_FINAL_RUNNER_TEMP
    workdir = tempfile.mkdtemp(dir=root)
    runner_temp = os.path.join(workdir, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    LAST_FINAL_RUNNER_TEMP = runner_temp
    # The retry's transcript, exactly where the shipped step's refusal probe
    # reads it: the claude-execution-output-retry artifact's directory.
    retry_dir = os.path.join(runner_temp, "implement-retry")
    os.makedirs(retry_dir)
    raw_path = os.path.join(retry_dir, "claude-execution-output.json")
    if transcript is not None:
        with open(raw_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(transcript)
    if verdict_run is not None:
        vdir = os.path.join(workdir, "verdict")
        os.makedirs(vdir, exist_ok=True)
        _, _, vout, _ = run_step(BASH, verdict_run, vdir, {
            "TRANSCRIPT_PATH": raw_path, "INTENDED_TURNS": "40",
            "RUN_LABEL": "retry",
            "GITHUB_ACTION_PATH": os.path.abspath(
                os.path.dirname(VERDICT_ACTION)),
            "KEEP_NORMALISED": "true"}, runner_temp)
        normalised = vout.get("normalised-transcript", "")
    if verdict_run is not None or normalised:
        rc, out, _, _ = run_step(BASH, STEPS_CACHE[RETRY_CONTEXT_STEP], workdir, {
            "NORMALISED": normalised, "COST_LINE": "", "GATE_OUTCOME": "",
            "FIRST_FAILURE": ""}, runner_temp)
        if rc != 0:
            sys.exit(f"::error::{RETRY_CONTEXT_STEP!r} exited {rc}: {out}")
        packed = os.path.join(runner_temp, "implement-retry-context")
        for name in os.listdir(packed):
            os.replace(os.path.join(packed, name), os.path.join(retry_dir, name))
    env = {
        "RETRY_RAN": "false",
        "PRIMARY_OK": "true", "PRIMARY_TRUNCATED": "false",
        "PRIMARY_CONVERGED": "true", "PRIMARY_REMAINING": "",
        "PRIMARY_TIER": PRIMARY_MODEL,
        "RETRY_OK": "", "RETRY_TRUNCATED": "", "RETRY_CONVERGED": "",
        "RETRY_REMAINING": "",
        "PRIMARY_REASON": "", "RETRY_REASON": "",
        "ESCALATION_MODEL": ESCALATION_MODEL,
    }
    env.update(env_overrides)
    return run_step(BASH, steps[FINAL_STEP], workdir, env, runner_temp)


def make_count_workspace(root, starting_count, starting_tier=None):
    branch = f"{SPEC_PREFIX}{SLUG}"
    work, repo, _, _ = make_workspace(root, prior_iteration=ITERATION)
    meta = {"stage": "implement", "iteration": int(ITERATION),
            "truncated_count": starting_count}
    if starting_tier is not None:
        meta["truncated_tier"] = starting_tier
    write_file(repo, f"{SPEC_DIR}/spec-meta.json", json.dumps(meta) + "\n")
    git_commit(repo, "implement: seed truncated_count")
    git_push(repo, branch)
    return work, repo, branch


def make_blocked_push_workspace(root, starting_count):
    """Same as make_count_workspace, but the bare remote rejects every push
    via a pre-receive hook — added AFTER the seed commit is pushed, so only
    the step under test's own push is affected (Maintainer Feedback:
    persist-failure handling)."""
    work, repo, branch = make_count_workspace(root, starting_count)
    hook_path = os.path.join(work, "remote.git", "hooks", "pre-receive")
    os.makedirs(os.path.dirname(hook_path), exist_ok=True)
    with open(hook_path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("#!/bin/sh\nexit 1\n")
    os.chmod(hook_path, 0o755)
    return work, repo, branch


def run_count_step(steps, repo, truncated, tier=None, escalation_model=ESCALATION_MODEL):
    """The three steps that record the count: the commit, the hardened push
    (only when the commit step asked for one), and the report. Returns the
    report step's (rc, output, outputs, summary), with every step's output."""
    runner_temp = tempfile.mkdtemp(dir=os.path.dirname(repo))
    if tier is None:
        tier = PRIMARY_MODEL if truncated == "true" else ""
    env = {"SLUG": SLUG, "SPEC_DIR": SPEC_DIR, "SPEC_PREFIX": SPEC_PREFIX,
           "TRUNCATED": truncated, "TIER": tier, "BOT_SLUG": BOT_SLUG,
           "ESCALATION_MODEL": escalation_model}
    rc, out, outputs, _ = run_step(BASH, steps[COUNT_STEP], repo, env, runner_temp)
    push_outcome = "skipped"
    if outputs.get("push") == "true":
        work = os.path.dirname(repo)
        push_env = dict(os.environ, PUSH_SERVER_URL="file://" + os.path.dirname(work),
                        GITHUB_REPOSITORY=os.path.basename(work) + "/remote")
        proc = subprocess.run(["bash", HARDENED_PUSH, f"{SPEC_PREFIX}{SLUG}",
                               outputs.get("head-sha", "")], cwd=repo, env=push_env,
                              capture_output=True, text=True)
        push_outcome = "success" if proc.returncode == 0 else "failure"
        out += proc.stdout + proc.stderr
    report_env = {"PUSH": outputs.get("push", ""), "PUSH_OUTCOME": push_outcome,
                  "COUNT": outputs.get("count", ""),
                  "PENDING_COUNT": outputs.get("pending-count", "")}
    rc2, out2, outputs2, summary2 = run_step(BASH, STEPS_CACHE[COUNT_REPORT_STEP], repo,
                                             report_env, runner_temp)
    return (rc or rc2), out + out2, outputs2, summary2


def run_effective_model_step(steps, root, truncated_tier, role=None):
    """Maintainer Feedback (tier persistence): "Resolve effective model
    tier" reads $SPEC_DIR/spec-meta.json's truncated_tier_role (or, for a
    record written before the role, truncated_tier) to decide whether the
    NEXT cycle continues on inputs.escalation-model."""
    workdir = tempfile.mkdtemp(dir=root)
    runner_temp = os.path.join(workdir, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    meta = {"stage": "implement", "iteration": int(ITERATION)}
    if truncated_tier is not None:
        meta["truncated_tier"] = truncated_tier
    if role is not None:
        meta["truncated_tier_role"] = role
    write_file(workdir, f"{SPEC_DIR}/spec-meta.json", json.dumps(meta) + "\n")
    env = {"SPEC_DIR": SPEC_DIR, "MODEL": PRIMARY_MODEL,
           "ESCALATION_MODEL": ESCALATION_MODEL}
    return run_step(BASH, steps[EFFECTIVE_MODEL_STEP], workdir, env, runner_temp)


GH_STUB = """#!/bin/sh
orig="$*"
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--body" ]; then
    printf '%s' "$2" > "$GH_BODY_FILE"
  fi
  shift
done
echo "gh $orig" >> "$GH_CALLS"
exit 0
"""


def run_dispatch_step(steps, env_overrides, root):
    workdir = tempfile.mkdtemp(dir=root)
    runner_temp = os.path.join(workdir, "runner_temp")
    bindir = os.path.join(workdir, "bin")
    body_file = os.path.join(workdir, "gh_body")
    calls_file = os.path.join(workdir, "gh_calls")
    os.makedirs(runner_temp, exist_ok=True)
    os.makedirs(bindir, exist_ok=True)
    open(body_file, "w").close()
    open(calls_file, "w").close()
    with open(os.path.join(bindir, "gh"), "w", encoding="utf-8",
              newline="\n") as fh:
        fh.write(GH_STUB)
    os.chmod(os.path.join(bindir, "gh"), 0o755)
    env = {
        "SPEC_DIR": SPEC_DIR, "ISSUE": "999", "ITERATION": "2", "MAX": "5",
        "CONVERGED": "false", "TRUNCATED": "false", "TRUNCATED_COUNT": "0",
        "TIER": PRIMARY_MODEL, "REMAINING": "",
        "SELF_WORKFLOW": "wing-commander-5-implement.yml", "NEXT_WORKFLOW": "",
        "APP_TOKEN": "x", "DISPATCH_TOKEN": "x",
        "GH_BODY_FILE": body_file, "GH_CALLS": calls_file,
        "GITHUB_SERVER_URL": "https://example.invalid",
        "GITHUB_REPOSITORY": "acme/repo", "GITHUB_RUN_ID": "1",
        "PATH": bindir + os.pathsep + os.environ["PATH"],
    }
    env.update(env_overrides)
    rc, out, outputs, summary = run_step(BASH, steps[DISPATCH_STEP], workdir,
                                         env, runner_temp)
    with open(body_file, encoding="utf-8") as fh:
        body = fh.read()
    with open(calls_file, encoding="utf-8") as fh:
        calls = fh.read()
    return rc, out, outputs, body, calls, summary


# ---------------------------------------------------------------------------
# Scenarios (contracts/truncated-cycle-coverage.md)
# ---------------------------------------------------------------------------

CYCLE_SCENARIOS = [
    dict(name="1: exhausted, Arm-A progress, no converge commit",
         tick_task=True, outside_file=False, advance=True, converge=False,
         # spec 059: base_unchecked=1 so the single tick empties the
         # outstanding count — this scenario is also MUTATIONS target #1
         # (removing the forced converged=false on the truncated path),
         # which needs a fixture where "no converge commit" alone would
         # newly satisfy the zero-unchecked convergence rule too, or the
         # mutation would no longer flip anything (research.md D5).
         base_checked=0, base_unchecked=1,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="true", truncated="true", converged="false")),
    dict(name="2: exhausted, only the lifecycle-record advance landed",
         tick_task=False, outside_file=False, advance=True, converge=False,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="false", truncated="false", converged="")),
    dict(name="2b: exhausted, only a standing instruction was ticked "
              "(specs/117 FR-003: not progress)",
         tick_task=False, tick_standing=True, outside_file=False, advance=True,
         converge=False, verdict="exhausted", cycle_result="failure",
         expect=dict(ok="false", truncated="false", converged="")),
    dict(name="3: exhausted, Arm-A-only progress",
         tick_task=True, outside_file=False, advance=True, converge=False,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="true", truncated="true", converged="false")),
    dict(name="4: exhausted, Arm-B-only progress",
         tick_task=False, outside_file=True, advance=True, converge=False,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="true", truncated="true", converged="false")),
    dict(name="4b: exhausted, outside-file commit authored by a third party",
         tick_task=False, outside_file=True, advance=True, converge=False,
         outside_author="Maintainer <m@example.invalid>",
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="false", truncated="false", converged="")),
    dict(name="4c: exhausted, a mid-cycle rebase imports a bot-authored default-branch commit",
         tick_task=False, outside_file=False, advance=True, converge=False,
         import_main_commit=True,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="false", truncated="false", converged="")),
    dict(name="4d: exhausted, the agent added then reverted an outside file",
         tick_task=False, outside_file=True, outside_revert=True,
         advance=True, converge=False,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="true", truncated="true", converged="false")),
    dict(name="4e: 4d with git log's output paced, as a loaded runner delivers "
              "it -- Arm B must not read SIGPIPE as no progress (#999)",
         tick_task=False, outside_file=True, outside_revert=True,
         advance=True, converge=False, paced_git=True,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="true", truncated="true", converged="false")),
    dict(name="5: ordinary failure, no progress at all",
         tick_task=False, outside_file=False, advance=False, converge=False,
         verdict="failed", cycle_result="failure",
         expect=dict(ok="false", truncated="false", converged="")),
    dict(name="5b: ordinary failure with incidental progress markers",
         tick_task=True, outside_file=False, advance=True, converge=False,
         verdict="failed", cycle_result="failure",
         expect=dict(ok="false", truncated="false", converged="")),
    dict(name="6a: normal successful cycle, no converge commit, tasks still "
              "outstanding (spec 059: not converged — the fixture's tasks.md "
              "still has unchecked boxes; Gate 99 owns the zero-unchecked "
              "convergence rule itself, this scenario is here only for the "
              "ok/truncated classification)",
         tick_task=True, outside_file=False, advance=True, converge=False,
         verdict="healthy", cycle_result="success",
         expect=dict(ok="true", truncated="false", converged="false")),
    dict(name="6b: normal successful cycle, converge commit present (not yet converged)",
         tick_task=True, outside_file=False, advance=True, converge=True,
         verdict="healthy", cycle_result="success",
         expect=dict(ok="true", truncated="false", converged="false")),
    dict(name="US2: exhausted with progress, but a converge: commit is ALSO "
              "present (cut off after its convergence pass ran) — the scan "
              "must be skipped entirely, not run and overridden",
         tick_task=True, outside_file=False, advance=True, converge=True,
         verdict="exhausted", cycle_result="failure",
         expect=dict(ok="true", truncated="true", converged="false")),
    dict(name="7: CYCLE_RESULT=success AND VERDICT=exhausted together, with "
              "qualifying progress",
         tick_task=True, outside_file=False, advance=True, converge=False,
         verdict="exhausted", cycle_result="success",
         expect=dict(ok="true", truncated="true", converged="false")),
]

SCENARIOS_BY_NAME = {s["name"]: s for s in CYCLE_SCENARIOS}


def run_cycle_scenario(steps, scenario, root):
    """(rc, out, outputs, failures) for one CYCLE_SCENARIOS entry."""
    work, repo, base_sha, _ = build_scenario(
        root, tick_task=scenario["tick_task"], outside_file=scenario["outside_file"],
        outside_author=scenario.get("outside_author"),
        outside_revert=scenario.get("outside_revert", False),
        import_main_commit=scenario.get("import_main_commit", False),
        tick_standing=scenario.get("tick_standing", False),
        advance=scenario["advance"], converge=scenario["converge"],
        base_checked=scenario.get("base_checked", 0),
        base_unchecked=scenario.get("base_unchecked", 3))
    rc, out, outputs, summary = run_cycle_step(
        steps, repo, base_sha, verdict=scenario["verdict"],
        cycle_result=scenario["cycle_result"],
        paced_git=scenario.get("paced_git", False))
    failures = []
    where = scenario["name"]
    if rc != 0:
        failures.append(f"{where}: {CYCLE_STEP!r} exited {rc}: {out.strip()}")
        return rc, out, outputs, failures
    for key, want in scenario["expect"].items():
        got = outputs.get(key, "")
        if got != want:
            failures.append(f"{where}: expected {key}={want!r}, got {got!r}")
    return rc, out, outputs, failures


def suite_cycle(steps, root):
    failures = []
    for scenario in CYCLE_SCENARIOS:
        _, _, _, f = run_cycle_scenario(steps, scenario, root)
        failures.extend(f)
    return failures


# ---------------------------------------------------------------------------
# US4 — the retry, when it itself truncates, is classified by the identical
# rule against ITS OWN base (research.md D7, FR-016) — not the primary
# attempt's base, which would let the retry inherit the primary's partial
# progress even if the retry itself achieved nothing.
# ---------------------------------------------------------------------------

def build_retry_scenario(root, *, retry_tick_task, retry_outside_file,
                          retry_advance=True, retry_outside_author=None,
                          retry_outside_second=False):
    """Primary attempt ticks ONE task and fails to advance (hence a retry
    fires); the retry's own base is the tip AFTER that partial push. The
    retry's own commits are layered on top of that.
    """
    work, repo, base_sha, branch = make_workspace(root, 0, 3)
    write_file(repo, f"{SPEC_DIR}/tasks.md", _tasks_md(1, 2))
    git_commit(repo, "implement: primary partial progress")
    git_push(repo, branch)
    retry_base_sha = rev_parse(repo)
    if retry_tick_task:
        write_file(repo, f"{SPEC_DIR}/tasks.md", _tasks_md(2, 1))
        git_commit(repo, "implement: retry ticks another task")
    if retry_outside_file:
        write_file(repo, "src/feature.py", "feature\n")
        git_commit(repo, "implement: retry adds feature file",
                   author=retry_outside_author)
        if retry_outside_second:
            write_file(repo, "src/feature.py", "feature, revised\n")
            git_commit(repo, "implement: retry revises feature file",
                       author=retry_outside_author)
    if retry_advance:
        write_file(repo, f"{SPEC_DIR}/spec-meta.json", _meta(ITERATION))
        git_commit(repo, "implement: retry advances lifecycle record")
    git_push(repo, branch)
    return work, repo, base_sha, retry_base_sha, branch


def check_retry_no_own_progress(root):
    """FR-016: a retry that itself achieves nothing must NOT be carried
    forward, even though the primary attempt DID make partial progress —
    proving the base used is the retry's own, not the original.
    """
    failures = []
    _, repo, base_sha, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=False, retry_outside_file=False)
    steps = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    rc, out, outputs, _ = run_retry_step(
        steps, repo, retry_base_sha, verdict="exhausted", retry_result="failure")
    where = "retry with no progress of its own (measured against retry-base)"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
    else:
        if outputs.get("ok") != "false" or outputs.get("truncated") != "false":
            failures.append(
                f"{where}: expected ok=false/truncated=false (the retry's own "
                f"delta shows no progress), got ok={outputs.get('ok')!r}, "
                f"truncated={outputs.get('truncated')!r}")

    # Demonstrating WHY the base matters: feeding the ORIGINAL (pre-primary)
    # base to the identical, unmutated step text would wrongly show progress
    # (the primary attempt's own partial work), which is exactly the failure
    # mode research.md D7 requires "Read back retry outcome" to avoid by
    # reading steps.retry-base.outputs.base-sha, not steps.base.outputs.base-sha.
    rc2, out2, outputs2, _ = run_retry_step(
        steps, repo, base_sha, verdict="exhausted", retry_result="failure")
    if rc2 == 0 and outputs2.get("truncated") == "true":
        pass  # confirms the base choice is load-bearing; not itself a failure
    else:
        failures.append(
            "retry-base-matters sanity check: feeding the ORIGINAL base to "
            "the same step text unexpectedly did not show spurious progress "
            "— the demonstration that base choice matters no longer holds; "
            "update this check alongside the step.")
    return failures


def check_retry_with_own_progress(root):
    """FR-016: a retry that DOES make its own progress is carried forward,
    identically to the primary-cycle rule (US1 Scenario 1's shape, but for
    the retry step)."""
    failures = []
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=True, retry_outside_file=False)
    steps = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    rc, out, outputs, _ = run_retry_step(
        steps, repo, retry_base_sha, verdict="exhausted", retry_result="failure")
    where = "retry with its own progress (measured against retry-base)"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
        return failures
    for key, want in (("ok", "true"), ("truncated", "true"), ("converged", "false")):
        got = outputs.get(key, "")
        if got != want:
            failures.append(f"{where}: expected {key}={want!r}, got {got!r}")
    return failures


def check_retry_arm_b_paced_git(root):
    """#999 on the retry read-back: two qualifying outside commits, with
    git log's output paced as on a loaded runner, are still the retry's
    own progress."""
    failures = []
    steps = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=False, retry_outside_file=True,
        retry_outside_second=True)
    rc, out, outputs, _ = run_retry_step(
        steps, repo, retry_base_sha, verdict="exhausted",
        retry_result="failure", paced_git=True)
    where = "retry with two Arm-B commits and paced git log output (#999)"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
    elif outputs.get("ok") != "true" or outputs.get("truncated") != "true":
        failures.append(f"{where}: expected ok=true/truncated=true, got "
                        f"ok={outputs.get('ok')!r}, "
                        f"truncated={outputs.get('truncated')!r}")
    return failures


def check_paced_git_windows_path():
    """The shim must exec the real git by a path bash can run as-is."""
    real = r"C:\Program Files\Git\cmd\git.EXE"
    shim = render_paced_git(real)
    if '"C:/Program Files/Git/cmd/git.EXE"' not in shim:
        return ["paced-git shim keeps the Windows backslashes in the real git's "
                "path, so bash looks it up on PATH and the shim fails with 127."]
    return []


def check_retry_arm_b_grep_pipe_mutation(root):
    """FR-019 shape for the retry mirror of _mut_restore_arm_b_grep_pipe:
    putting #999's grep pipe back in the RETRY step must flip the paced
    two-commit scenario to no progress, proving the shim still races."""
    mutated = {RETRY_STEP: _restore_arm_b_grep_pipe(STEPS_CACHE[RETRY_STEP])}
    if mutated[RETRY_STEP] == STEPS_CACHE[RETRY_STEP]:
        return ["mutation 'restore Arm B grep pipe (retry)' changed nothing - "
                "the code it edits was rewritten."]
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=False, retry_outside_file=True,
        retry_outside_second=True)
    rc, out, outputs, _ = run_retry_step(
        mutated, repo, retry_base_sha, verdict="exhausted",
        retry_result="failure", paced_git=True)
    if rc == 0 and outputs.get("ok") == "false":
        print("Mutation OK — restore Arm B grep pipe (retry): caught (paced "
              "git log now wrongly reads as no progress).")
        return []
    return [f"mutation survived: restoring the retry step's Arm B grep pipe "
            f"did not flip the paced two-commit scenario (rc={rc}, "
            f"outputs={outputs})"]


def check_retry_arm_b_author_filter(root):
    """PR #258 review B1: Arm B on the RETRY path, both directions - a
    bot-authored outside commit is the retry's own progress; a third-party
    one is not."""
    failures = []
    steps = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=False, retry_outside_file=True)
    rc, out, outputs, _ = run_retry_step(
        steps, repo, retry_base_sha, verdict="exhausted", retry_result="failure")
    where = "retry with Arm-B-only progress (bot-authored outside commit)"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
    elif outputs.get("ok") != "true" or outputs.get("truncated") != "true":
        failures.append(f"{where}: expected ok=true/truncated=true, got "
                        f"ok={outputs.get('ok')!r}, "
                        f"truncated={outputs.get('truncated')!r}")

    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=False, retry_outside_file=True,
        retry_outside_author="Maintainer <m@example.invalid>")
    rc, out, outputs, _ = run_retry_step(
        steps, repo, retry_base_sha, verdict="exhausted", retry_result="failure")
    where = "retry: outside commit authored by a third party"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
    elif outputs.get("ok") != "false" or outputs.get("truncated") != "false":
        failures.append(f"{where}: expected ok=false/truncated=false (a "
                        f"third-party push is not the retry's own progress), "
                        f"got ok={outputs.get('ok')!r}, "
                        f"truncated={outputs.get('truncated')!r}")
    return failures


def check_retry_author_filter_mutation(root):
    """PR #258 review B1: FR-019 shape for the retry mirror of
    _mut_drop_author_filter - stripping the author filter from the RETRY
    step must flip the third-party scenario to spurious progress."""
    mutated = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    mutated[RETRY_STEP] = mutated[RETRY_STEP].replace(
        ' --author="$AGENT_AUTHOR_RE"', "", 1)
    if mutated[RETRY_STEP] == STEPS_CACHE[RETRY_STEP]:
        return ["mutation 'drop author filter (retry)' changed nothing - "
                "the code it edits was rewritten."]
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=False, retry_outside_file=True,
        retry_outside_author="Maintainer <m@example.invalid>")
    rc, out, outputs, _ = run_retry_step(
        mutated, repo, retry_base_sha, verdict="exhausted", retry_result="failure")
    if rc == 0 and outputs.get("ok") == "true" and outputs.get("truncated") == "true":
        print("Mutation OK — drop author filter (retry): caught (a "
              "third-party push now wrongly reads as the retry's own "
              "progress).")
        return []
    return [f"mutation survived: dropping the retry step's author filter "
            f"did not flip the third-party scenario (rc={rc}, "
            f"outputs={outputs})"]


def check_retry_success_and_exhausted_together(root):
    """Maintainer Feedback: RETRY_RESULT=success and VERDICT=exhausted can
    co-occur on the retry path too (the action step reported the same
    fast/slow race the primary attempt can), and must still classify by the
    VERDICT=exhausted rule, not the plain-success rule."""
    failures = []
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=True, retry_outside_file=False)
    steps = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    rc, out, outputs, _ = run_retry_step(
        steps, repo, retry_base_sha, verdict="exhausted", retry_result="success")
    where = "retry: RETRY_RESULT=success and VERDICT=exhausted together"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
        return failures
    for key, want in (("ok", "true"), ("truncated", "true"), ("converged", "false")):
        got = outputs.get(key, "")
        if got != want:
            failures.append(f"{where}: expected {key}={want!r}, got {got!r}")
    return failures


def check_final_selects_retry_truncated(root):
    """T008/T009: "Consolidate final outcome" selects the RETRY's truncated
    value when the retry ran, and the PRIMARY's when it did not — same
    selection rule already governing ok/converged/remaining/tier.

    Maintainer Feedback (tier persistence): the selected `tier` must not be
    merely PRINTED in the lifecycle comment — it must be the tier the NEXT
    cycle actually runs on. This is proven end to end below: feed the
    escalation-tier `tier` this function already asserts into "Record
    truncated-cycle count" (the persist half) and then into "Resolve
    effective model tier" (the read half, run at the START of the next
    cycle), and confirm the next cycle's resolved model really is
    inputs.escalation-model — not just the value logged to the issue.
    """
    failures = []
    steps = {FINAL_STEP: STEPS_CACHE[FINAL_STEP]}
    rc, out, outputs, _ = run_final_step(steps, {
        "RETRY_RAN": "true", "PRIMARY_TRUNCATED": "false",
        "RETRY_TRUNCATED": "true", "RETRY_OK": "true", "RETRY_CONVERGED": "false",
    }, root)
    if rc != 0:
        failures.append(f"final(retry ran): exited {rc}: {out.strip()}")
        return failures
    if outputs.get("truncated") != "true" or outputs.get("tier") != ESCALATION_MODEL:
        failures.append(
            f"final(retry ran): expected truncated=true, tier={ESCALATION_MODEL!r} "
            f"(the retry's own values), got truncated={outputs.get('truncated')!r}, "
            f"tier={outputs.get('tier')!r}")
        return failures

    rc2, out2, outputs2, _ = run_final_step(steps, {
        "RETRY_RAN": "false", "PRIMARY_TRUNCATED": "true", "PRIMARY_OK": "true",
        "PRIMARY_CONVERGED": "false",
    }, root)
    if rc2 != 0:
        failures.append(f"final(retry did not run): exited {rc2}: {out2.strip()}")
    elif outputs2.get("truncated") != "true" or outputs2.get("tier") != PRIMARY_MODEL:
        failures.append(
            f"final(retry did not run): expected truncated=true, "
            f"tier={PRIMARY_MODEL!r} (the primary's own values), got "
            f"truncated={outputs2.get('truncated')!r}, tier={outputs2.get('tier')!r}")

    # The round trip: persist the escalation-tier `tier` this function just
    # asserted, then read it back as the NEXT cycle's effective model.
    _, repo, _ = make_count_workspace(root, 0)
    count_steps = {COUNT_STEP: STEPS_CACHE[COUNT_STEP]}
    rc3, out3, outputs3, _ = run_count_step(
        count_steps, repo, outputs["truncated"], tier=outputs["tier"])
    if rc3 != 0:
        failures.append(f"count(persist carried tier): exited {rc3}: {out3.strip()}")
        return failures

    effective_steps = {EFFECTIVE_MODEL_STEP: STEPS_CACHE[EFFECTIVE_MODEL_STEP]}
    rc4, out4, outputs4, _ = run_step(
        BASH, effective_steps[EFFECTIVE_MODEL_STEP], repo,
        {"SPEC_DIR": SPEC_DIR, "MODEL": PRIMARY_MODEL, "ESCALATION_MODEL": ESCALATION_MODEL},
        tempfile.mkdtemp(dir=os.path.dirname(repo)))
    if rc4 != 0:
        failures.append(f"effective-model(after persisting carried tier): exited {rc4}: {out4.strip()}")
    elif outputs4.get("model") != ESCALATION_MODEL:
        failures.append(
            f"effective-model(after persisting carried tier): expected the NEXT "
            f"cycle to resolve model={ESCALATION_MODEL!r} (the carried escalation "
            f"tier, not just printed in the lifecycle comment), got "
            f"{outputs4.get('model')!r}")
    return failures


# The transcript shape a spend/rate-limit-killed retry actually leaves
# (pinned from issue #231's failing run, 32675877971): an init record still
# claiming the escalation model, one synthetic assistant message, and a
# result whose modelUsage is empty and cost zero — the escalation model
# never answered.
REFUSED_RETRY_TRANSCRIPT = json.dumps([
    {"type": "system", "subtype": "init", "model": ESCALATION_MODEL},
    {"type": "rate_limit_event"},
    {"type": "assistant", "message": {"model": "<synthetic>", "content": [
        {"type": "text", "text": "You've hit your org's monthly spend limit"}]}},
    {"type": "result", "subtype": "success", "is_error": True, "num_turns": 1,
     "total_cost_usd": 0, "modelUsage": {}},
])

# A retry that genuinely ran (and failed) on the escalation model.
SERVED_RETRY_TRANSCRIPT = json.dumps([
    {"type": "system", "subtype": "init", "model": ESCALATION_MODEL},
    {"type": "result", "subtype": "success", "is_error": True, "num_turns": 12,
     "total_cost_usd": 3.21,
     "modelUsage": {ESCALATION_MODEL: {"outputTokens": 999}}},
])

RETRY_FAILED_ENV = {
    "RETRY_RAN": "true", "RETRY_OK": "false", "RETRY_TRUNCATED": "false",
    "RETRY_CONVERGED": "",
    "RETRY_REASON": "the retry's agent step itself finished 'failure' "
                    "before completing its work",
}

REFUSAL_MARKER = "refused before its first model response"


def check_final_refused_retry_attribution(root):
    """Issue #231's stall notice read "last attempt on `claude-opus-5`" for a
    spend-limit stall whose escalation retry never received a single model
    response (modelUsage == {}, total_cost_usd == 0) — every real model turn
    was the primary tier's. "Consolidate final outcome" must reattribute
    exactly that stall's tier/reason to the primary attempt, and ONLY that
    stall's: a retry that really ran on the escalation model keeps its tier,
    a missing or result-less transcript degrades to today's behavior, and an
    ok=true (carried-forward) retry is never rewritten no matter what the
    transcript says, because its tier feeds "Record truncated-cycle count"."""
    failures = []
    steps = {FINAL_STEP: STEPS_CACHE[FINAL_STEP]}

    for label, transcript, want_tier, want_reattributed in (
        ("refused retry: no model usage, zero cost",
         REFUSED_RETRY_TRANSCRIPT, PRIMARY_MODEL, True),
        ("retry that really ran on the escalation model",
         SERVED_RETRY_TRANSCRIPT, ESCALATION_MODEL, False),
        ("no transcript at all", None, ESCALATION_MODEL, False),
        ("transcript with no result record",
         json.dumps([{"type": "system", "subtype": "init"}]),
         ESCALATION_MODEL, False),
    ):
        rc, out, outputs, _ = run_final_step(
            steps, dict(RETRY_FAILED_ENV), root, transcript=transcript)
        where = f"final(refused-retry: {label})"
        if rc != 0:
            failures.append(f"{where}: exited {rc}: {out.strip()}")
            continue
        if outputs.get("tier") != want_tier:
            failures.append(f"{where}: expected tier={want_tier!r}, got "
                            f"{outputs.get('tier')!r}")
        reason = outputs.get("reason", "")
        if (REFUSAL_MARKER in reason) != want_reattributed:
            failures.append(
                f"{where}: expected the refusal note "
                f"{'present' if want_reattributed else 'absent'} in the "
                f"reason, got reason={reason!r}")
        if want_reattributed and RETRY_FAILED_ENV["RETRY_REASON"] not in reason:
            failures.append(
                f"{where}: the retry's own reason must survive the "
                f"reattribution (the maintainer still needs to know HOW the "
                f"retry died), got reason={reason!r}")

    # The carry-forward guard: an ok=true truncated retry keeps the
    # escalation tier even against a refusal-shaped transcript — this tier
    # is what "Record truncated-cycle count" persists for the next cycle.
    rc, out, outputs, _ = run_final_step(steps, {
        "RETRY_RAN": "true", "RETRY_OK": "true", "RETRY_TRUNCATED": "true",
        "RETRY_CONVERGED": "false",
    }, root, transcript=REFUSED_RETRY_TRANSCRIPT)
    where = "final(refused-retry: ok=true carried retry)"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
    elif outputs.get("tier") != ESCALATION_MODEL:
        failures.append(
            f"{where}: expected tier={ESCALATION_MODEL!r} untouched (it "
            f"feeds the truncated_tier carry-forward), got "
            f"{outputs.get('tier')!r}")
    return failures


def check_refused_retry_guard_mutation(root):
    """FR-019 pattern: drop the `ok != true` gate on the refusal probe and an
    ok=true carried-forward retry with a refusal-shaped transcript gets its
    tier rewritten to the primary model — the corrupted value "Record
    truncated-cycle count" would then persist as truncated_tier. The
    unmutated step passes this scenario in
    check_final_refused_retry_attribution; the mutant must flip it, proving
    the guard is load-bearing and not decorative."""
    original = STEPS_CACHE[FINAL_STEP]
    mutated = original.replace(' && [ "$ok" != "true" ]', '')
    if mutated == original:
        return ["mutation 'drop the refusal probe's ok guard' changed "
                "nothing — the code it edits was rewritten. Update the "
                "mutation so this harness keeps proving it can fail."]
    steps = {FINAL_STEP: mutated}
    rc, _, outputs, _ = run_final_step(steps, {
        "RETRY_RAN": "true", "RETRY_OK": "true", "RETRY_TRUNCATED": "true",
        "RETRY_CONVERGED": "false",
    }, root, transcript=REFUSED_RETRY_TRANSCRIPT)
    if rc == 0 and outputs.get("tier") == PRIMARY_MODEL:
        print("Mutation OK — drop the refusal probe's ok guard: caught "
              "(an ok=true carried retry now gets tier rewritten).")
        return []
    return [f"mutation survived: dropping the refusal probe's ok guard did "
            f"not rewrite an ok=true carried retry's tier (got rc={rc}, "
            f"tier={outputs.get('tier')!r}). Fix the scenario, not the "
            f"mutation."]


# #575: the refusal probe's `refused` value, observed directly. The line is
# inserted just before the shipped step branches on it, so the harness
# sees exactly what the branch sees -- one line, or several.
REFUSED_PROBE_ANCHOR = '  if [ "$refused" = "true" ]; then\n'
REFUSED_PROBE_LINE = ('  printf \'%s\' "${refused-__unset__}" '
                      '> "$RUNNER_TEMP/refused.probe"\n')


def _instrument_refused(final_run):
    if final_run.count(REFUSED_PROBE_ANCHOR) != 1:
        return None
    return final_run.replace(REFUSED_PROBE_ANCHOR,
                             REFUSED_PROBE_LINE + REFUSED_PROBE_ANCHOR)


def _read_refused():
    path = os.path.join(LAST_FINAL_RUNNER_TEMP, "refused.probe")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _ndjson(records):
    return "".join(json.dumps(r) + "\n" for r in records)


_REFUSED_RECS = json.loads(REFUSED_RETRY_TRANSCRIPT)
_SERVED_RECS = json.loads(SERVED_RETRY_TRANSCRIPT)

# (label, transcript, run the verdict composite?, normalised-copy override,
#  expected `refused`, expected tier). A None expected `refused` means only
#  "not true" is asserted: that row pins the degrade path, whose value is
#  whatever today's per-document read makes of the raw file.
REFUSAL_PROBE_SCENARIOS = [
    ("NDJSON refused retry", _ndjson(_REFUSED_RECS), True, None,
     "true", PRIMARY_MODEL),
    ("NDJSON retry that really ran", _ndjson(_SERVED_RECS), True, None,
     "false", ESCALATION_MODEL),
    ("array refused retry with non-object records",
     json.dumps([7, "x", None, False] + _REFUSED_RECS), True, None,
     "true", PRIMARY_MODEL),
    ("NDJSON refused retry with non-object records",
     "7\n\"x\"\n" + _ndjson(_REFUSED_RECS) + "false\n", True, None,
     "true", PRIMARY_MODEL),
    ("single-array refused retry (today's shape)", REFUSED_RETRY_TRANSCRIPT,
     True, None, "true", PRIMARY_MODEL),
    ("single-array retry that really ran (today's shape)",
     SERVED_RETRY_TRANSCRIPT, True, None, "false", ESCALATION_MODEL),
    ("no normalised copy: single-array refused retry read raw",
     REFUSED_RETRY_TRANSCRIPT, False, None, "true", PRIMARY_MODEL),
    ("no normalised copy: single-array served retry read raw",
     SERVED_RETRY_TRANSCRIPT, False, None, "false", ESCALATION_MODEL),
    ("named copy missing on disk: single-array refused retry read raw",
     REFUSED_RETRY_TRANSCRIPT, False, "/nonexistent/wc-agent-verdict.gone",
     "true", PRIMARY_MODEL),
    ("no normalised copy: NDJSON degrades as before, never fails the step",
     _ndjson(_REFUSED_RECS), False, None, None, ESCALATION_MODEL),
    ("no transcript at all", None, True, None, "", ESCALATION_MODEL),
]


def _run_refusal_probe_scenarios(final_run, verdict_run, root):
    """Every REFUSAL_PROBE_SCENARIOS row against `final_run` (already
    instrumented); returns {label: failure-or-None}."""
    results = {}
    steps = {FINAL_STEP: final_run}
    for (label, transcript, with_verdict, override, want_refused,
         want_tier) in REFUSAL_PROBE_SCENARIOS:
        overrides = dict(RETRY_FAILED_ENV)
        rc, out, outputs, _ = run_final_step(
            steps, overrides, root, transcript=transcript,
            verdict_run=verdict_run if with_verdict else None,
            normalised=override or "")
        refused = _read_refused()
        problem = None
        if rc != 0:
            problem = f"exited {rc}: {out.strip()[:300]}"
        elif refused is None:
            problem = "the refusal probe never ran"
        elif want_refused is not None and refused != want_refused:
            problem = (f"expected refused={want_refused!r} on one line, got "
                       f"{refused!r}")
        elif want_refused is None and refused == "true":
            problem = f"expected refused not 'true', got {refused!r}"
        elif outputs.get("tier") != want_tier:
            problem = (f"expected tier={want_tier!r}, got "
                       f"{outputs.get('tier')!r}")
        elif (REFUSAL_MARKER in outputs.get("reason", "")) != (
                want_tier == PRIMARY_MODEL):
            problem = (f"refusal note presence does not match tier: "
                       f"reason={outputs.get('reason')!r}")
        results[label] = problem
    return results


def check_final_refusal_probe_reads_normalised(root):
    """#575: the refusal probe read the transcript per document with no
    `objects` filter, so an NDJSON transcript made `refused` one line per
    document ("false\nfalse\nfalse\ntrue", never equal to "true") and a
    non-object record was a jq error that `|| true` turned into "". It
    now reads the normalised copy the SHIPPED wing-commander-agent-verdict
    step keeps -- driven here for real, not stubbed -- and falls back to
    the raw file exactly as before when there is no copy."""
    failures = []
    final_run = _instrument_refused(STEPS_CACHE[FINAL_STEP])
    if final_run is None:
        return [f"final(refusal probe): the anchor {REFUSED_PROBE_ANCHOR!r} "
                f"is not in {FINAL_STEP!r} exactly once -- the probe was "
                f"rewritten; re-point the instrumentation, do not drop it."]
    verdict_run = find_step(VERDICT_ACTION, VERDICT_ACTION_STEP)["run"]
    for label, problem in _run_refusal_probe_scenarios(
            final_run, verdict_run, root).items():
        if problem:
            failures.append(f"final(refusal probe: {label}): {problem}")

    # The wiring the scenarios above assume: the retry verdict step keeps
    # its copy, and the retry context step is handed its path.
    verdict_with = (find_step(STAGE, RETRY_VERDICT_STEP).get("with") or {})
    if str(verdict_with.get("keep-normalised-transcript")) != "true":
        failures.append(
            f"{RETRY_VERDICT_STEP!r} no longer passes "
            f"keep-normalised-transcript: 'true', so the refusal probe in "
            f"{FINAL_STEP!r} always reads the raw transcript per document.")
    context_env = (find_step(STAGE, RETRY_CONTEXT_STEP).get("env") or {})
    if "steps.retry-verdict.outputs.normalised-transcript" not in str(
            context_env.get("NORMALISED", "")):
        failures.append(
            f"{RETRY_CONTEXT_STEP!r} no longer sets NORMALISED from "
            f"steps.retry-verdict.outputs.normalised-transcript.")
    return failures


def check_refusal_probe_source_mutations(root):
    """Each mutation must turn at least one row of
    REFUSAL_PROBE_SCENARIOS red that the shipped step passes."""
    failures = []
    shipped = STEPS_CACHE[FINAL_STEP]
    verdict_run = find_step(VERDICT_ACTION, VERDICT_ACTION_STEP)["run"]
    guard = ('if [ -s "$retry_normalised" ]; '
             'then probe_source="$retry_normalised"; fi')
    for label, mutated, verdict_mut in (
        ("read the raw transcript per document even when a normalised "
         "copy exists (the #575 defect)",
         shipped.replace(guard, ":"), None),
        ("read the normalised copy unguarded, with no raw-file fallback",
         shipped.replace(guard, 'probe_source="$retry_normalised"'), None),
        ("the verdict composite deletes the copy it was asked to keep",
         shipped,
         verdict_run.replace(
             'if [ -n "$normalised" ] && [ "$normalised" != '
             '"$normalised_output" ]; then',
             'if [ -n "$normalised" ]; then', 1)),
    ):
        if mutated == shipped and verdict_mut in (None, verdict_run):
            failures.append(f"mutation {label!r} changed nothing -- the code "
                            f"it edits was rewritten. Update the mutation.")
            continue
        instrumented = _instrument_refused(mutated)
        if instrumented is None:
            failures.append(f"mutation {label!r} removed the probe anchor.")
            continue
        results = _run_refusal_probe_scenarios(
            instrumented, verdict_mut or verdict_run, root)
        red = [k for k, v in results.items() if v]
        if red:
            print(f"Mutation OK — {label}: caught ({len(red)} refusal-probe "
                  f"scenario(s) red, e.g. {red[0]!r}: {results[red[0]]}).")
        else:
            failures.append(f"mutation survived: {label} -- every refusal-"
                            f"probe scenario still passed. Fix the "
                            f"scenarios, not the mutation.")
    return failures


def check_effective_model_tier(root):
    """Maintainer Feedback (tier persistence, FR-007/FR-021): "Resolve
    effective model tier" must fall back to inputs.model whenever no tier
    is carried (a fresh spec, or one that never truncated), and must select
    inputs.escalation-model ONLY when the persisted truncated_tier equals
    inputs.escalation-model exactly — not merely because some tier was
    persisted (e.g. an ordinary-tier value must not itself trigger
    escalation)."""
    failures = []
    steps = {EFFECTIVE_MODEL_STEP: STEPS_CACHE[EFFECTIVE_MODEL_STEP]}

    for label, carried_tier, role, want in (
        ("no carried tier (fresh spec)", None, None, PRIMARY_MODEL),
        ("carried tier is the ordinary tier", PRIMARY_MODEL, None, PRIMARY_MODEL),
        ("carried tier is the escalation tier", ESCALATION_MODEL, None, ESCALATION_MODEL),
        ("carried tier is the ordinary tier, by role", PRIMARY_MODEL, "primary", PRIMARY_MODEL),
        ("carried tier is the escalation tier, by role", ESCALATION_MODEL, "escalation",
         ESCALATION_MODEL),
        # #889 (found by the code review of #970): a model-default bump
        # between two cycles changes the escalation tier's ID; the role
        # still carries the escalation forward instead of a cold restart.
        ("carried escalation tier's ID was bumped since (#889)", BUMPED_FROM_MODEL, "escalation",
         ESCALATION_MODEL),
        ("an ordinary-role tier whose ID is unknown stays ordinary", BUMPED_FROM_MODEL, "primary",
         PRIMARY_MODEL),
    ):
        rc, out, outputs, _ = run_effective_model_step(steps, root, carried_tier, role)
        where = f"effective-model({label})"
        if rc != 0:
            failures.append(f"{where}: exited {rc}: {out.strip()}")
        elif outputs.get("model") != want:
            failures.append(f"{where}: expected model={want!r}, got {outputs.get('model')!r}")
    return failures


def _mut_remove_tier_carry_read(steps):
    """Break the READ half of the tier carry-over: the effective-model step
    stops honoring a persisted escalation tier and always falls back to
    inputs.model — the failure mode this whole Maintainer Feedback item
    exists to prevent (a carried-forward top-tier cycle silently
    cold-restarting on the ordinary tier)."""
    steps[EFFECTIVE_MODEL_STEP] = steps[EFFECTIVE_MODEL_STEP].replace(
        'if [ -n "$ESCALATION_MODEL" ] && { [ "$role" = "escalation" ] || '
        '{ [ -z "$role" ] && [ "$carried" = "$ESCALATION_MODEL" ]; }; }; then',
        'if false; then', 1)


def check_tier_carry_over_mutation(root):
    """FR-019 shape: removing the carry-over read must fail
    check_effective_model_tier's escalation-tier case."""
    mutated = {EFFECTIVE_MODEL_STEP: STEPS_CACHE[EFFECTIVE_MODEL_STEP]}
    _mut_remove_tier_carry_read(mutated)
    if mutated[EFFECTIVE_MODEL_STEP] == STEPS_CACHE[EFFECTIVE_MODEL_STEP]:
        return ["mutation 'remove tier carry-over read' changed nothing — "
                "the code it edits was rewritten."]
    rc, out, outputs, _ = run_effective_model_step(mutated, root, ESCALATION_MODEL)
    if rc == 0 and outputs.get("model") == PRIMARY_MODEL:
        print("Mutation OK — remove tier carry-over read: caught (now "
              "wrongly falls back to the ordinary tier).")
        return []
    return [f"mutation survived: removing the tier carry-over read did not "
            f"flip the escalation-tier case back to the ordinary tier "
            f"(got rc={rc}, outputs={outputs})"]


# ---------------------------------------------------------------------------
# US5 — the consecutive-truncation counter and lifecycle-issue reporting
# ---------------------------------------------------------------------------

def check_counter(root):
    failures = []
    steps = {COUNT_STEP: STEPS_CACHE[COUNT_STEP]}

    _, repo1, _ = make_count_workspace(root, 1)
    rc, out, outputs, _ = run_count_step(steps, repo1, "true")
    if rc != 0:
        failures.append(f"counter(start=1, truncated=true): exited {rc}: {out.strip()}")
    elif outputs.get("count") != "2":
        failures.append(f"counter(start=1, truncated=true): expected count=2, "
                        f"got {outputs.get('count')!r}")

    _, repo2, _ = make_count_workspace(root, 2)
    rc2, out2, outputs2, _ = run_count_step(steps, repo2, "false")
    if rc2 != 0:
        failures.append(f"counter(start=2, truncated=false): exited {rc2}: {out2.strip()}")
    elif outputs2.get("count") != "0":
        failures.append(f"counter(start=2, truncated=false): expected count=0 "
                        f"(reset on completed/failed), got {outputs2.get('count')!r}")

    _, repo3, _ = make_count_workspace(root, 2)
    rc3, out3, outputs3, _ = run_count_step(steps, repo3, "true")
    if rc3 != 0:
        failures.append(f"counter(start=2, truncated=true): exited {rc3}: {out3.strip()}")
    elif outputs3.get("count") != "3":
        failures.append(f"counter(start=2, truncated=true): expected count=3 "
                        f"(a second consecutive truncation), got {outputs3.get('count')!r}")
    return failures


def _read_meta(repo):
    with open(os.path.join(repo, SPEC_DIR, "spec-meta.json"), encoding="utf-8") as fh:
        return json.load(fh)


def check_tier_role_persisted(root):
    """#889 (found by the code review of #970): "Record truncated-cycle
    count" records the carried tier's ROLE beside its ID, and a cycle
    truncated on the escalation tier just before a model-default bump is
    read back on the bumped escalation tier, not cold-restarted."""
    failures = []
    steps = {COUNT_STEP: STEPS_CACHE[COUNT_STEP]}
    for label, tier, want in (("on the escalation tier", ESCALATION_MODEL, "escalation"),
                              ("on the ordinary tier", PRIMARY_MODEL, "primary")):
        _, repo, _ = make_count_workspace(root, 0)
        rc, out, _o, _ = run_count_step(steps, repo, "true", tier=tier)
        role = _read_meta(repo).get("truncated_tier_role")
        if rc != 0 or role != want:
            failures.append(f"tier-role(truncated {label}): expected truncated_tier_role="
                            f"{want!r}, got {role!r} (rc={rc}): {out.strip()}")
    _, repo, _ = make_count_workspace(root, 1, starting_tier=ESCALATION_MODEL)
    rc, out, _o, _ = run_count_step(steps, repo, "true", tier=ESCALATION_MODEL)
    if rc != 0 or _read_meta(repo).get("truncated_tier_role") != "escalation":
        failures.append("tier-role(record written before the role): a second truncation "
                        f"must add the role, got {_read_meta(repo)!r} (rc={rc}): {out.strip()}")
    rc, out, _o, _ = run_count_step(steps, repo, "false")
    if rc != 0 or "truncated_tier_role" in _read_meta(repo):
        failures.append("tier-role(reset): a completed cycle must drop the role, got "
                        f"{_read_meta(repo)!r} (rc={rc}): {out.strip()}")

    # The round trip across a bump: truncated on the old escalation ID,
    # read back by a cycle whose escalation-model input is the new ID.
    _, repo, _ = make_count_workspace(root, 0)
    rc, out, _o, _ = run_count_step(steps, repo, "true", tier=BUMPED_FROM_MODEL,
                                    escalation_model=BUMPED_FROM_MODEL)
    if rc != 0:
        failures.append(f"tier-role(bump round trip): the count step exited {rc}: {out.strip()}")
        return failures
    rc, out, outputs, _ = run_step(
        BASH, STEPS_CACHE[EFFECTIVE_MODEL_STEP], repo,
        {"SPEC_DIR": SPEC_DIR, "MODEL": PRIMARY_MODEL, "ESCALATION_MODEL": ESCALATION_MODEL},
        tempfile.mkdtemp(dir=os.path.dirname(repo)))
    if rc != 0 or outputs.get("model") != ESCALATION_MODEL:
        failures.append(f"tier-role(bump round trip): a cycle truncated on {BUMPED_FROM_MODEL!r} "
                        f"must continue on the bumped escalation tier {ESCALATION_MODEL!r}, got "
                        f"{outputs.get('model')!r} (rc={rc}): {out.strip()}")
    return failures


def check_reporting(root):
    failures = []
    steps = {DISPATCH_STEP: STEPS_CACHE[DISPATCH_STEP]}

    rc, out, outputs, body, calls, _ = run_dispatch_step(steps, {
        "TRUNCATED": "true", "ITERATION": "2", "MAX": "5",
        "TRUNCATED_COUNT": "3", "SELF_WORKFLOW": "wing-commander-5-implement.yml",
    }, root)
    where = "below-cap truncated report (FR-013, FR-015)"
    if rc != 0:
        failures.append(f"{where}: exited {rc}: {out.strip()}")
    else:
        if "failed" in body.lower():
            failures.append(f"{where}: body must never say 'failed': {body!r}")
        if "3" not in body:
            failures.append(f"{where}: body must carry the consecutive-"
                            f"truncation count (3): {body!r}")
        if "workflow run wing-commander-5-implement.yml" not in calls:
            failures.append(f"{where}: expected the next cycle to still be "
                            f"dispatched; gh calls were: {calls!r}")

    rc2, out2, outputs2, body2, calls2, _ = run_dispatch_step(steps, {
        "TRUNCATED": "true", "ITERATION": "5", "MAX": "5",
        "TRUNCATED_COUNT": "4", "NEXT_WORKFLOW": "wing-commander-6-finalize.yml",
    }, root)
    where2 = "at-cap truncated report (FR-014)"
    if rc2 != 0:
        failures.append(f"{where2}: exited {rc2}: {out2.strip()}")
    else:
        if "ran out of turns before it could assess what remained" not in body2:
            failures.append(f"{where2}: expected the 'ran out of turns before "
                            f"it could assess what remained' wording: {body2!r}")
        if "```markdown\n\n```" in body2 or "```markdown\n```" in body2:
            failures.append(f"{where2}: body presents an empty fenced "
                            f"remaining-work block: {body2!r}")
        if "workflow run wing-commander-6-finalize.yml" not in calls2:
            failures.append(f"{where2}: expected finalize to still be "
                            f"dispatched (converged=false); gh calls were: "
                            f"{calls2!r}")
    return failures


def _run_annotation_step(step_key, root, truncated, reason=""):
    workdir = tempfile.mkdtemp(dir=root)
    runner_temp = os.path.join(workdir, "runner_temp")
    os.makedirs(runner_temp, exist_ok=True)
    env = {"TRUNCATED": truncated, "REASON": reason}
    return run_step(BASH, STEPS_CACHE[step_key], workdir, env, runner_temp)


def check_annotation_kind(root):
    """Maintainer Feedback: a carried-forward (truncated) cycle must not be
    annotated or shown red the way a genuine failure is — "Fail loud on
    non-healthy agent verdict" defers verdict='exhausted' entirely to
    "Report exhausted cycle classification", which must emit a green
    ::notice:: for a truncated cycle and keep the red ::error:: for a
    genuinely failed exhausted run (FR-013, FR-015). Checked on both the
    cycle and the retry copy."""
    failures = []
    for label, step_key in (("cycle", CYCLE_ANNOTATION_STEP),
                            ("retry", RETRY_ANNOTATION_STEP)):
        rc, out, _, _ = _run_annotation_step(step_key, root, "true")
        where = f"annotation({label}, truncated)"
        if rc != 0:
            failures.append(f"{where}: expected exit 0 (step stays green), "
                            f"got {rc}: {out.strip()}")
        if "::error::" in out:
            failures.append(f"{where}: must not emit ::error:: for a "
                            f"carried-forward cycle: {out.strip()}")
        if "::notice::" not in out:
            failures.append(f"{where}: expected a ::notice:: naming the "
                            f"truncation: {out.strip()}")

        rc2, out2, _, _ = _run_annotation_step(
            step_key, root, "false", reason="no qualifying progress")
        where2 = f"annotation({label}, genuinely failed)"
        if rc2 == 0:
            failures.append(f"{where2}: expected a non-zero exit (the step "
                            f"still shows red) for a genuinely failed "
                            f"exhausted run, got 0: {out2.strip()}")
        if "::error::" not in out2:
            failures.append(f"{where2}: expected ::error:: for a genuinely "
                            f"failed exhausted run: {out2.strip()}")
    return failures


def check_persist_failure(root):
    """Maintainer Feedback (persist-failure handling): when "Record
    truncated-cycle count"'s own commit+push is rejected (e.g. raced by a
    scheduled auto-rebase force-push), it must report an explicit "unknown"
    marker rather than the computed-but-never-persisted count."""
    failures = []
    steps = {COUNT_STEP: STEPS_CACHE[COUNT_STEP]}
    work, repo, _ = make_blocked_push_workspace(root, 1)
    rc, out, outputs, _ = run_count_step(steps, repo, "true")
    where = "persist failure (push rejected by remote hook)"
    if outputs.get("count") != "unknown":
        failures.append(f"{where}: expected count='unknown' when the push "
                        f"is rejected, not a stale or fabricated number, "
                        f"got {outputs.get('count')!r}")
    if "::error::" not in out:
        failures.append(f"{where}: expected an ::error:: annotation naming "
                        f"the persist failure: {out.strip()}")
    return failures


def check_reporting_persist_failure(root):
    """Maintainer Feedback: "Dispatch next step" must say the count could
    not be recorded rather than printing the raw "unknown" marker as if it
    were a number (FR-011, FR-012, SC-007)."""
    failures = []
    steps = {DISPATCH_STEP: STEPS_CACHE[DISPATCH_STEP]}
    # Two arrivals of the same situation: the recorder step reported
    # "unknown" (its push was rejected), or it died before its first
    # echo count= and the output is EMPTY (#248) - the reader must not
    # render either as if it were a number.
    for count_value, arrival in (("unknown", "an 'unknown' marker"),
                                 ("", "an empty output")):
        rc, out, outputs, body, calls, _ = run_dispatch_step(steps, {
            "TRUNCATED": "true", "ITERATION": "2", "MAX": "5",
            "TRUNCATED_COUNT": count_value,
            "SELF_WORKFLOW": "wing-commander-5-implement.yml",
        }, root)
        where = f"below-cap truncated report with {arrival}"
        if rc != 0:
            failures.append(f"{where}: exited {rc}: {out.strip()}")
            continue
        if "consecutive truncations: unknown" in body:
            failures.append(f"{where}: must not print the raw 'unknown' "
                            f"marker as if it were a count: {body!r}")
        if "consecutive truncations: )" in body:
            failures.append(f"{where}: rendered an empty count as "
                            f"'truncations: )' - FR-010 said it must "
                            f"never: {body!r}")
        if "could not be recorded" not in body:
            failures.append(f"{where}: expected wording that the count "
                            f"could not be recorded this cycle: {body!r}")
    return failures


# ---------------------------------------------------------------------------
# US6 — mutations (FR-019) and the reflexive gate-wiring check (FR-020)
# ---------------------------------------------------------------------------

def _mut_remove_forced_false(steps):
    """Let the converge-commit scan run unconditionally instead of forcing
    converged=false on the truncated path (research.md D4's rejected shape)."""
    # The truncated-path rule now lives in decide-implement-outcome.sh; the
    # step hands it TRUNCATED, so withholding that is the same regression.
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        'decision="$(OK="$ok" TRUNCATED="$truncated"',
        'decision="$(OK="$ok" TRUNCATED=false', 1)


def _mut_remove_no_progress_guard(steps):
    """Classify any exhausted+advanced run as truncated without checking
    either arm."""
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        'if [ "$arm_a" = "true" ] || [ "$arm_b" = "true" ]; then',
        'if true; then', 1)


def _mut_drop_arm_a(steps):
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        'if [ "$arm_a" = "true" ] || [ "$arm_b" = "true" ]; then',
        'if [ "$arm_b" = "true" ]; then', 1)


def _mut_drop_arm_b(steps):
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        'if [ "$arm_a" = "true" ] || [ "$arm_b" = "true" ]; then',
        'if [ "$arm_a" = "true" ]; then', 1)


def _mut_drop_author_filter(steps):
    """Widen Arm B back to any-diff-at-all, the pre-#248 shape that counted
    an auto-rebase or maintainer push as the agent's own progress."""
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        ' --author="$AGENT_AUTHOR_RE"', "", 1)


def _mut_drop_not_default_branch(steps):
    """Drop the default-branch bound so rebase-imported commits count again
    (PR #258 review F2)."""
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        ' "${not_default[@]}"', "", 1)


def _mut_count_advance_as_progress(steps):
    """Widen Arm B to no longer exclude $SPEC_DIR, so the lifecycle-record
    advance commit itself (which lives inside $SPEC_DIR) satisfies Arm B —
    a different mechanism than removing the guard outright."""
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        ' -- . ":(exclude)$SPEC_DIR/**")" ]',
        ')" ]', 1)


def _restore_arm_b_grep_pipe(text):
    """#999's pre-fix shape: Arm B piped `git log` into `grep -q .`, so under
    pipefail a SIGPIPE'd git read as no progress."""
    return text.replace(
        'if [ -n "$(git log -1 -E ', 'if git log -E ', 1).replace(
        ' ":(exclude)$SPEC_DIR/**")" ]; then',
        ' ":(exclude)$SPEC_DIR/**" | grep -q .; then', 1)


def _mut_restore_arm_b_grep_pipe(steps):
    steps[CYCLE_STEP] = _restore_arm_b_grep_pipe(steps[CYCLE_STEP])


def _mut_widen_exhausted_to_failed(steps):
    """Widen BOTH the advance-detection gate and the branch selector — a
    mutation that widened only the selector would still gate "advanced" on
    CYCLE_RESULT=='success', so a "failed" verdict would never reach the
    (mutated) truncated branch at all."""
    steps[CYCLE_STEP] = steps[CYCLE_STEP].replace(
        '[ "$VERDICT" = "exhausted" ]',
        '[ "$VERDICT" = "exhausted" ] || [ "$VERDICT" = "failed" ]')


def _swap_branch_priority(text, cond_a, cond_b):
    """Reorder `if cond_a; then BODY_A elif cond_b; then BODY_B else ...`
    (top-level statements in the captured `run:` text sit at column 0 — YAML
    strips the block scalar's own indentation) to check cond_b FIRST —
    swapping which check wins when both are true at once, without deleting
    either arm's body (Maintainer Feedback: a future edit could reintroduce
    this check-order bug, silently preferring the plain-success path over
    the progress-arm test whenever CYCLE_RESULT/RETRY_RESULT=='success' and
    VERDICT=='exhausted' both hold)."""
    if_a = f'if [ {cond_a} ]; then\n'
    elif_b = f'elif [ {cond_b} ]; then\n'
    start = text.index(if_a)
    mid = text.index(elif_b, start)
    # +1 keeps the newline that separates body_b from "else" attached to
    # body_b itself, so it does not fuse with the reordered elif that
    # follows it below (else_pos points at that newline, not past it).
    else_pos = text.index('\nelse\n', mid)
    end = else_pos + 1
    body_a = text[start + len(if_a):mid]
    body_b = text[mid + len(elif_b):end]
    new_segment = (f'if [ {cond_b} ]; then\n' + body_b +
                  f'elif [ {cond_a} ]; then\n' + body_a)
    return text[:start] + new_segment + text[end:]


def _mut_swap_check_order_cycle(steps):
    steps[CYCLE_STEP] = _swap_branch_priority(
        steps[CYCLE_STEP], '"$VERDICT" = "exhausted"', '"$CYCLE_RESULT" = "success"')


def _mut_swap_check_order_retry(steps):
    steps[RETRY_STEP] = _swap_branch_priority(
        steps[RETRY_STEP], '"$VERDICT" = "exhausted"', '"$RETRY_RESULT" = "success"')


def check_retry_swap_order_mutation(root):
    """FR-019 shape for the retry path's mirror of the check-order mutation
    (the cycle copy is covered via MUTATIONS/scenario 7)."""
    mutated = {RETRY_STEP: STEPS_CACHE[RETRY_STEP]}
    _mut_swap_check_order_retry(mutated)
    if mutated[RETRY_STEP] == STEPS_CACHE[RETRY_STEP]:
        return ["mutation 'swap check order (retry)' changed nothing — "
                "the code it edits was rewritten."]
    _, repo, _, retry_base_sha, _ = build_retry_scenario(
        root, retry_tick_task=True, retry_outside_file=False)
    rc, out, outputs, _ = run_retry_step(
        mutated, repo, retry_base_sha, verdict="exhausted", retry_result="success")
    if rc == 0 and outputs.get("ok") == "true" and outputs.get("truncated") == "false":
        print("Mutation OK — swap check order (retry): caught (now wrongly "
              "reports truncated=false for the co-occurrence case).")
        return []
    return [f"mutation survived: swap check order (retry) did not flip the "
            f"RETRY_RESULT=success/VERDICT=exhausted co-occurrence scenario "
            f"to ok=true/truncated=false (got rc={rc}, outputs={outputs})"]


MUTATIONS = [
    ("remove the forced converged=false on the truncated path",
     _mut_remove_forced_false, "1: exhausted, Arm-A progress, no converge commit",
     {"converged": "true"}),
    ("remove the no-progress guard",
     _mut_remove_no_progress_guard, "2: exhausted, only the lifecycle-record advance landed",
     {"truncated": "true"}),
    ("drop Arm A (task-checkbox count)",
     _mut_drop_arm_a, "3: exhausted, Arm-A-only progress",
     {"truncated": "false"}),
    ("drop Arm B (outside-spec-dir file change)",
     _mut_drop_arm_b, "4: exhausted, Arm-B-only progress",
     {"truncated": "false"}),
    ("dropping Arm B's author filter counts third-party pushes as progress",
     _mut_drop_author_filter, "4b: exhausted, outside-file commit authored by a third party",
     {"ok": "true", "truncated": "true"}),
    ("dropping the default-branch bound counts rebase-imported commits as progress",
     _mut_drop_not_default_branch, "4c: exhausted, a mid-cycle rebase imports a bot-authored default-branch commit",
     {"ok": "true", "truncated": "true"}),
    ("count the lifecycle-record advance itself as progress",
     _mut_count_advance_as_progress, "2: exhausted, only the lifecycle-record advance landed",
     {"truncated": "true"}),
    ("piping Arm B's git log into grep -q reads a SIGPIPE'd git as no progress (#999)",
     _mut_restore_arm_b_grep_pipe,
     "4e: 4d with git log's output paced, as a loaded runner delivers it -- "
     "Arm B must not read SIGPIPE as no progress (#999)",
     {"ok": "false"}),
    ("widen VERDICT=='exhausted' to also match 'failed'",
     _mut_widen_exhausted_to_failed, "5b: ordinary failure with incidental progress markers",
     {"ok": "true", "truncated": "true"}),
    ("swap the priority of the VERDICT=='exhausted' / CYCLE_RESULT=='success' checks",
     _mut_swap_check_order_cycle,
     "7: CYCLE_RESULT=success AND VERDICT=exhausted together, with qualifying progress",
     {"ok": "true", "truncated": "false"}),
]


def check_gate_wired():
    """FR-020's reflexive check — mirrors Gate 25's own D7 pattern
    (verify-lifecycle-gate-retry.py's check_gate_wired): this script cannot
    see its own absence from a workflow it isn't in, so it reads
    lint-workflows.yml directly and confirms Gate 30 is present, enabled,
    and invokes this script by path."""
    wf = yaml.safe_load(open(LINT_WORKFLOW, encoding="utf-8")) or {}
    for job in (wf.get("jobs") or {}).values():
        for step in (job or {}).get("steps") or []:
            name = (step or {}).get("name") or ""
            if name.startswith(GATE_PREFIX):
                if str(step.get("if", "")).strip().lower() == "false":
                    return [f"{GATE_PREFIX} step is present in {LINT_WORKFLOW} "
                            f"but disabled (if: false) — its own coverage "
                            f"would not run (FR-020)."]
                if THIS_SCRIPT not in str(step.get("run", "")):
                    return [f"{GATE_PREFIX} step in {LINT_WORKFLOW} does not "
                            f"invoke {THIS_SCRIPT} — the gate registry entry "
                            f"and this script have drifted apart (FR-020)."]
                return []
    return [f"no step named {GATE_PREFIX!r} found in {LINT_WORKFLOW} — this "
            f"script's own coverage would not run if it were dropped from "
            f"the registry (FR-020)."]


STEPS_CACHE = {}


def load_steps():
    for name in (CYCLE_STEP, RETRY_STEP, FINAL_STEP, COUNT_STEP, COUNT_REPORT_STEP, DISPATCH_STEP,
                 EFFECTIVE_MODEL_STEP, CYCLE_ANNOTATION_STEP, RETRY_ANNOTATION_STEP,
                 RETRY_CONTEXT_STEP):
        STEPS_CACHE[name] = find_step(STAGE, name)["run"]
    return STEPS_CACHE


def main():
    global BASH
    use_utf8_stdout()
    ensure_jq()
    BASH = resolve_bash()
    if not shutil.which("git"):
        sys.exit("::error::git is not on PATH. The shipped steps under test "
                 "commit and push, so nothing here can run without it.")

    steps = load_steps()
    root = tempfile.mkdtemp()
    failures = []
    try:
        failures.extend(suite_cycle(steps, root))
        failures.extend(check_retry_no_own_progress(root))
        failures.extend(check_retry_with_own_progress(root))
        failures.extend(check_retry_arm_b_author_filter(root))
        failures.extend(check_retry_arm_b_paced_git(root))
        failures.extend(check_paced_git_windows_path())
        failures.extend(check_retry_success_and_exhausted_together(root))
        failures.extend(check_final_selects_retry_truncated(root))
        failures.extend(check_final_refused_retry_attribution(root))
        failures.extend(check_refused_retry_guard_mutation(root))
        failures.extend(check_final_refusal_probe_reads_normalised(root))
        failures.extend(check_refusal_probe_source_mutations(root))
        failures.extend(check_effective_model_tier(root))
        failures.extend(check_counter(root))
        failures.extend(check_tier_role_persisted(root))
        failures.extend(check_reporting(root))
        failures.extend(check_annotation_kind(root))
        failures.extend(check_persist_failure(root))
        failures.extend(check_reporting_persist_failure(root))

        for label, apply_mutation, target_name, expect_wrong in MUTATIONS:
            mutated = copy.deepcopy(steps)
            apply_mutation(mutated)
            if mutated[CYCLE_STEP] == steps[CYCLE_STEP]:
                print(f"::error::mutation {label!r} changed nothing — the "
                      f"code it edits was rewritten. Update the mutation so "
                      f"this harness keeps proving it can fail.")
                failures.append(f"mutation inapplicable: {label}")
                continue
            scenario = SCENARIOS_BY_NAME[target_name]
            rc, out, outputs, _ = run_cycle_scenario(mutated, scenario, root)
            wrong = rc == 0 and all(
                outputs.get(k) == v for k, v in expect_wrong.items())
            if wrong:
                print(f"Mutation OK — {label}: caught "
                      f"(now wrongly reports {expect_wrong}).")
            else:
                print(f"::error::MUTATION SURVIVED — reintroducing {label!r} "
                      f"did not flip scenario {target_name!r} to "
                      f"{expect_wrong} (got rc={rc}, outputs={outputs}, "
                      f"out={out!r}). Fix the scenarios, not the mutation.")
                failures.append(f"mutation survived: {label}")

        failures.extend(check_retry_swap_order_mutation(root))
        failures.extend(check_retry_author_filter_mutation(root))
        failures.extend(check_retry_arm_b_grep_pipe_mutation(root))
        failures.extend(check_tier_carry_over_mutation(root))
        failures.extend(check_gate_wired())
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print(f"truncated cycle carry-forward: {len(CYCLE_SCENARIOS)} cycle "
          f"scenario(s), {len(MUTATIONS)} mutation(s); {len(failures)} "
          f"failure(s).")
    for f in failures:
        print(f"::error::{f}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()

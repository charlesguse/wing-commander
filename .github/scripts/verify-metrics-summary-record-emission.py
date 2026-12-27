#!/usr/bin/env python3
"""Gate — every wing-commander-metrics-summary invocation emits a
conforming, non-colliding metrics record (specs/043-durable-metrics-record,
tasks.md Phase 9 T061 / FR-009 / FR-010).

WHY THIS EXISTS
---------------
T001-T005 built record emission and T047-T056 (User Story 5) shipped gates
for the record's SHAPE (verify-metrics-record-schema.py) and for the
persistence/rollup layer that consumes records once they exist. Nothing
exercised the shipped "Render agent run metrics summary" step itself against
a real transcript to prove it actually PRODUCES that shape end to end — the
degraded-record branch (missing/empty/unparseable transcript, T003) and the
one-job-many-invocations case (T009's cycle/retry/progress sites sharing a
job, T061) shipped as reasoned-through code, never as executed code.

This runs the SHIPPED `run:` block, extracted from the composite action's
YAML exactly the way Gate 11 (verify-metrics-turn-accounting.py) does — no
copied logic to drift out of sync — and validates the record it writes with
the real verify-metrics-record-schema.py gate rather than re-deriving the
schema here.

It also pins the composite's `cost-line` output (FR-031c) on both the
healthy and the degraded branch, and asserts the formatter behind it has
NO other home: it was once pasted into 12 "Compute cost line" run-blocks
across 9 stage workflows, where a rounding fix would have had to land 12
times with nothing failing on a drifted copy. A copy reappearing in any
workflow OR composite action under .github/actions/ fails here.

specs/065-intake-silent-path-cost gave the per-stage cost REPORT the same
treatment (FR-010a): the report that carries that line to the lifecycle
issue was itself three pasted copies (#366 in clarify, #377 in plan and
tasks) before it became one composite, so
`case_cost_report_has_exactly_one_home` fails on either the retired step
names reappearing or a second consumer of the cost line inside a file that
has adopted the shared report.

Every "Compute cost line" call site also runs inside a job whose
`container: image:` is a caller-supplied input, never one this repo
controls (implement.yml's verify-image-prerequisites checks a tool only
for PRESENCE, not for which shell Actions resolves by default inside that
image). None of these `run:` steps declared a `shell:` key, so each one's
own `set -uo pipefail` line ran under `sh -e {0}`, the runner's default
for any unpinned step inside a container whether or not the image has bash
(.claude/skills/container-shell-safety/SKILL.md) -- on an adopter image
whose `/bin/sh` is not bash, that `sh` does not understand `-o pipefail`
and dies with "Illegal option -o pipefail" before the step ever writes its
output. Every call site now pins `shell: bash` so the step
runs under the same bash `required-tools.txt` already requires the image
to carry, independent of container shell-resolution.

PR #293's own review of that fix found the bug is not specific to
"Compute cost line": ANY `run:` step in a caller-supplied-container job
whose body calls `set ... pipefail` and declares no `shell:` is exposed
the same way, and 26 such steps existed in the same 9 workflows this
fix already touches (rebase.yml's "Attempt rebase", pr-conversation.yml's
PR-identity/qualification and act/dispatch/report steps, and others) --
patched alongside the original 12. `case_container_pipefail_steps_pin_shell_bash`
below checks the general class, not just the one step name, across every
workflow -- so a future `set ... pipefail` step anywhere in scope fails
this gate at PR time without waiting for it to crash against a real
adopter image first.

That same review found 65 more sites carrying the identical gap in
watchdog.yml and auto-update-spec-kit.yml -- large enough that fixing them
was scoped out of PR #293 and tracked as its own follow-up, with the two
files temporarily excluded from this case so it could ship without
failing on debt it didn't create. That follow-up has since landed: both
files are fixed and the case now checks every workflow with no exclusions.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_gate_registry import ACTIONS_DIR, workflow_files  # noqa: E402
from wc_workflow_step_scripts import read_workflow_text  # noqa: E402
from wc_shell_harness import (  # noqa: E402
    ensure_jq, find_step, resolve_bash, run_step, use_utf8_stdout)
from wc_shell_pin import (  # noqa: E402
    composite_run_input_exprs, effective_shell, env_host_path_misuses,
    host_path_exprs, host_path_misuses, is_container_bound, pins_bash)

ACTION = ".github/actions/wing-commander-metrics-summary/action.yml"
STEP_NAME = "Render agent run metrics summary"
ACTION_DIR = os.path.abspath(os.path.dirname(ACTION))
BRANCH_ADVANCE_ACTION = ".github/actions/wing-commander-branch-advance/action.yml"
BRANCH_ADVANCE_STEP_NAME = "Record branch advance"
SCHEMA_GATE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "verify-metrics-record-schema.py")
TRANSCRIPT_NAME = "claude-execution-output.json"
# Matches `pipefail` anywhere in the same `set` command -- not just when it
# is bundled into one `-...o` flag group or immediately follows `set -o` --
# so forms like `set -e -o pipefail` or `set -o errexit -o pipefail` are
# caught too, not just `set -eo pipefail` / `set -o pipefail`.
PIPEFAIL_RE = re.compile(r"\bset\b[^\n;&|]*\bpipefail\b")

# specs/065-intake-silent-path-cost: the uniform per-stage cost report's one
# home, the bespoke reports it retired, and the workflow-local output every
# stage's cost statement must now reach the issue through it rather than
# around it. See case_cost_report_has_exactly_one_home below.
COST_REPORT_ACTION = "wing-commander-cost-report"
RETIRED_REPORT_STEPS = (
    "Report cost of a reply that answered nothing",   # #366, clarify
    "Report cost of an auto-mode hand-off",           # #377, plan + tasks
)
COST_LINE_REF = "steps.cost-line.outputs.line"

failures = []
MUTATING = False
BASH = None
SCRIPT = find_step(ACTION, STEP_NAME)["run"]


def fail(case, msg):
    failures.append(f"{case}: {msg}")
    prefix = "note: (expected, mutation phase) " if MUTATING else \
        f"::error file={ACTION}::"
    print(f"{prefix}{case}: {msg}")


def note(msg):
    print(f"note: {msg}")


# --- shared, cached workflow-file access --------------------------------
# main() runs run_suite() three times (real / mutated / residual) as part
# of the mutation self-test below, but SCRIPT/MUTATING -- what the mutation
# actually varies -- is the composite action's run: block, never a workflow
# file. Every case that scans .github/workflows therefore produces the same
# result all three times; parsing the whole directory three times over is
# pure waste that grows with the workflow count (31 files today, up from
# the 9 this gate's docstring originally cited). Caching here, once, is
# also the single place an unparseable workflow gets reported -- see
# verify-gate-23.py's convention this mirrors: an unreadable workflow is an
# unchecked workflow, not a file quietly dropped from every case's coverage.
#
# Every workflow is read through read_workflow_text(), which puts back each
# step body that moved into .github/scripts/board-loop-steps/*.sh: a paste
# in a moved body is a paste in its workflow (case_moved_step_bodies_are_scanned).
_WORKFLOW_DOCS = None
_WORKFLOW_TEXTS = None


def _read_workflow(path):
    """A workflow's text with its moved step bodies back in place."""
    return read_workflow_text(path)


def _workflow_docs(case):
    """Every .github/workflows/*.yml, YAML-parsed once and cached."""
    global _WORKFLOW_DOCS
    if _WORKFLOW_DOCS is None:
        docs = {}
        for path in workflow_files():
            try:
                docs[path] = yaml.safe_load(_read_workflow(path)) or {}
            except yaml.YAMLError as exc:
                docs[path] = None
                fail(case, f"{path}: could not parse as YAML ({exc}) -- "
                           f"cannot confirm its steps are covered, so this "
                           f"gate fails rather than silently dropping the "
                           f"file from coverage.")
        _WORKFLOW_DOCS = docs
    return _WORKFLOW_DOCS


def _workflow_texts():
    """Every .github/workflows/*.yml, raw text, read once and cached."""
    global _WORKFLOW_TEXTS
    if _WORKFLOW_TEXTS is None:
        _WORKFLOW_TEXTS = {path: _read_workflow(path)
                           for path in workflow_files()}
    return _WORKFLOW_TEXTS


# --- transcript builders (mirrors Gate 11's shape) --------------------------
def assistant(mid):
    return [{"type": "assistant", "parent_tool_use_id": None,
             "message": {"id": mid, "content": []}}]


def result(**kw):
    base = {"type": "result", "subtype": "success", "num_turns": 12,
            "duration_ms": 45000, "total_cost_usd": 1.5,
            "usage": {"input_tokens": 100, "output_tokens": 200,
                      "cache_read_input_tokens": 10,
                      "cache_creation_input_tokens": 5},
            "modelUsage": {"claude-sonnet-5": {
                "inputTokens": 100, "outputTokens": 200,
                "cacheReadInputTokens": 10, "cacheCreationInputTokens": 5,
                "costUSD": 1.5}}}
    base.update(kw)
    return [base]


def healthy_transcript(main=5):
    recs = []
    for i in range(main):
        recs += assistant(f"msg_{i}")
    return recs + result()


def validate_schema(case, record):
    """Reuse the real schema gate rather than re-deriving its rules here."""
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-schema-check-")
    try:
        record_path = os.path.join(tmp, "record.json")
        with open(record_path, "w", encoding="utf-8") as f:
            json.dump(record, f)
        proc = subprocess.run([sys.executable, SCHEMA_GATE, record_path],
                              capture_output=True, text=True)
        if proc.returncode != 0:
            fail(case, "produced record failed verify-metrics-record-schema.py: "
                       + (proc.stdout + proc.stderr).strip())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_case(tmp, records=None, raw=None, missing=False, env_over=None):
    """Execute the shipped record-emission step once inside `tmp`.

    Returns (rc, outputs, summary, record, raw_output). `tmp` is reused
    across calls within one case so a caller can model several invocations
    sharing one job's $RUNNER_TEMP the way implement.yml's cycle/retry/
    progress sites do.
    """
    transcript_path = os.path.join(tmp, TRANSCRIPT_NAME)
    if missing:
        transcript_path = os.path.join(tmp, "does-not-exist.json")
    elif raw is not None:
        with open(transcript_path, "w", encoding="utf-8") as f:
            f.write(raw)
    elif records is not None:
        with open(transcript_path, "w", encoding="utf-8") as f:
            json.dump(records, f)

    record_path = os.path.join(tmp, "wing-commander-metrics-record.json")
    env = {
        "TRANSCRIPT_PATH": transcript_path,
        "MODEL": "claude-sonnet-5",
        "MAX_TURNS": "60",
        "CEILING": "150",
        "WARN_FRACTION": "0.8",
        "RUN_LABEL": "cycle",
        "VERDICT": "",
        "VERDICT_REASON": "",
        "RECORD_PATH": record_path,
        "STAGE": "implement",
        "SPEC_DIR": "specs/043-durable-metrics-record",
        "SPEC_ISSUE": "148",
        "SPEC_IDENTITY_IS_OWN": "true",
        "STEP_INDEX": "0",
        "RUN_ID": "555000111",
        "JOB_KEY": "cycle",
        "GITHUB_ACTION_PATH": ACTION_DIR,
    }
    if env_over:
        env.update(env_over)
    rc, output, outputs, summary = run_step(BASH, SCRIPT, tmp, env, tmp)
    record = None
    if os.path.exists(record_path):
        with open(record_path, encoding="utf-8") as f:
            try:
                record = json.load(f)
            except ValueError:
                record = None
    return rc, outputs, summary, record, output


# --- cases -------------------------------------------------------------
def case_healthy_transcript_emits_a_valid_record():
    case = "healthy transcript"
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
    try:
        rc, outputs, summary, record, output = run_case(
            tmp, records=healthy_transcript(main=5))
        if rc != 0:
            fail(case, f"exited {rc}: {output.strip()[:300]}")
            return
        if record is None:
            fail(case, "record-path was not written")
            return
        validate_schema(case, record)
        if record.get("record_available") is not True:
            fail(case, f"expected record_available true, got "
                       f"{record.get('record_available')!r}")
        if record.get("run", {}).get("record_key") != "555000111:cycle:0":
            fail(case, f"unexpected record_key "
                       f"{record.get('run', {}).get('record_key')!r}")
        if outputs.get("record-key") != record.get("run", {}).get("record_key"):
            fail(case, "record-key output did not match the written "
                       "record's run.record_key")
        if record.get("cost_usd") != 1.5:
            fail(case, f"expected cost_usd 1.5, got {record.get('cost_usd')!r}")
        if record.get("outcome") != "healthy":
            fail(case, f"expected outcome healthy, got {record.get('outcome')!r}")
        if not record.get("per_model_available") or len(record.get("per_model") or []) != 1:
            fail(case, f"expected exactly one per_model entry, got "
                       f"{record.get('per_model')!r}")
        if "$1.50" not in summary:
            fail(case, "the rendered summary's cost cell disagreed with "
                       "the record's cost_usd (expected $1.50)")
        want_line = "**Cost**: $1.50 · 5/60 turns · claude-sonnet-5"
        if outputs.get("cost-line") != want_line:
            fail(case, f"cost-line output: expected {want_line!r}, got "
                       f"{outputs.get('cost-line')!r} — the stage "
                       f"workflows' status comments post this verbatim")
        note("a healthy transcript produces a schema-valid record whose "
             "cost/outcome/per_model agree with the rendered "
             "$GITHUB_STEP_SUMMARY table, and a matching cost-line output")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _degraded_case(case, **run_kwargs):
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
    try:
        rc, outputs, _summary, record, output = run_case(tmp, **run_kwargs)
        if rc != 0:
            fail(case, f"exited {rc}: {output.strip()[:300]}")
            return
        if record is None:
            fail(case, "record-path was not written")
            return
        validate_schema(case, record)
        # The cost-line output degrades per-part, never to empty/absent:
        # cost and turns come from the (missing) transcript, the model is
        # caller-supplied and survives.
        want_line = "**Cost**: cost unavailable · turns unavailable · claude-sonnet-5"
        if outputs.get("cost-line") != want_line:
            fail(case, f"degraded cost-line output: expected {want_line!r}, "
                       f"got {outputs.get('cost-line')!r}")
        if record.get("record_available") is not False:
            fail(case, f"expected record_available false, got "
                       f"{record.get('record_available')!r}")
        if record.get("cost_available") is not False or record.get("cost_usd") is not None:
            fail(case, "degraded record must null out cost, not just mark "
                       "it unavailable")
        # T003: run/stage/spec/model still come from the job environment,
        # never from the (missing/broken) transcript.
        if record.get("stage") != "implement" or record.get("run", {}).get("job_key") != "cycle":
            fail(case, "degraded record must still carry the "
                       "job-environment fields (stage/run.job_key)")
        if record.get("model") != "claude-sonnet-5":
            fail(case, "degraded record must still carry the "
                       "caller-supplied model")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_missing_transcript_degrades():
    _degraded_case("missing transcript", missing=True)


def case_empty_transcript_degrades():
    _degraded_case("empty transcript file", raw="")


def case_unparseable_transcript_degrades():
    _degraded_case("unparseable transcript", raw="{not json at all")


def case_repeated_invocation_in_one_job_gets_distinct_record_keys():
    """implement.yml's cycle/retry/progress/branch-advance shape: one job,
    one shared $RUNNER_TEMP, four invocations at step_index 0/1/2/3 — each
    call site uploads its metrics-record artifact before the next runs
    (tasks.md T009-T011), so this captures each record immediately after
    its call, exactly as production does, then asserts none of the four
    record_keys collide. The fourth invocation (specs/050-branch-drift-
    sha-baseline) mirrors implement.yml's own "Record branch advance
    (cycle)" call site: an intentionally-absent transcript path plus
    populated branch/SHA/commits inputs."""
    case = "repeated invocation, distinct step_index"
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
    try:
        captured = []
        labels = {"0": "cycle", "1": "retry", "2": "progress",
                  "3": "branch advance"}
        for step_index in ("0", "1", "2", "3"):
            if step_index == "3":
                rc, _outputs, _summary, record, output = run_case(
                    tmp, missing=True,
                    env_over={
                        "STEP_INDEX": step_index,
                        "RUN_LABEL": labels[step_index],
                        "BRANCH": "spec/050-branch-drift-sha-baseline",
                        "BEFORE_SHA": "a" * 40,
                        "BEFORE_SHA_AVAILABLE": "true",
                        "AFTER_SHA": "b" * 40,
                        "AFTER_SHA_AVAILABLE": "true",
                        "COMMITS": "3",
                        "COMMITS_AVAILABLE": "true"})
            else:
                rc, _outputs, _summary, record, output = run_case(
                    tmp, records=healthy_transcript(main=3 + int(step_index)),
                    env_over={"STEP_INDEX": step_index,
                              "RUN_LABEL": labels[step_index]})
            if rc != 0:
                fail(case, f"step_index={step_index} exited {rc}: "
                           f"{output.strip()[:300]}")
                return
            if record is None:
                fail(case, f"step_index={step_index}: record-path was not "
                           f"written")
                return
            validate_schema(f"{case} (step_index={step_index})", record)
            captured.append(record)
        keys = [r["run"]["record_key"] for r in captured]
        if len(set(keys)) != 4:
            fail(case, f"expected 4 distinct record_keys across the job's "
                       f"four invocations, got {keys!r} — a downstream "
                       f"persist reading all four artifacts back could not "
                       f"tell them apart")
        branch_advance_record = captured[3]
        if branch_advance_record.get("record_available") is not False:
            fail(case, f"the branch-advance invocation's absent transcript "
                       f"must still degrade record_available to false, got "
                       f"{branch_advance_record.get('record_available')!r}")
        ba = branch_advance_record.get("branch_advance") or {}
        want_ba = {"available": True,
                   "branch": "spec/050-branch-drift-sha-baseline",
                   "before_sha": "a" * 40, "before_available": True,
                   "after_sha": "b" * 40, "after_available": True,
                   "commits": 3, "commits_available": True}
        if ba != want_ba:
            fail(case, f"branch_advance group did not match the inputs "
                       f"passed in: got {ba!r}, want {want_ba!r} — proves "
                       f"the transcript-degraded path and the "
                       f"branch_advance path are independent "
                       f"(specs/050-branch-drift-sha-baseline)")
        note(f"one job's four same-run_id/job_key invocations "
             f"(step_index 0/1/2/3) produced distinct record_keys: "
             f"{keys!r}, and the fourth's branch_advance group matched its "
             f"inputs despite an absent transcript")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# Frozen copy of implement.yml's pre-refactor "Record branch advance
# (cycle)" inline bash (specs/068-plan-tasks-branch-advance T004) -- the
# regression proof that extracting it into wing-commander-branch-advance
# (T002/T003) changed no value implement.yml records (FR-011). Deliberately
# NOT re-derived from the shipped composite -- find_step()-ing the new
# action here would just compare the new script with itself, proving
# nothing -- this is the literal text implement.yml carried before this
# feature's refactor, frozen as the one-time baseline
# case_branch_advance_composite_matches_pre_refactor_inline_bash diffs
# against.
PRE_REFACTOR_BRANCH_ADVANCE_SCRIPT = """set -uo pipefail
branch="${SPEC_PREFIX}${SLUG}"
echo "branch=$branch" >> "$GITHUB_OUTPUT"

before_sha="$BASE_SHA"
before_available=false
[ -n "$before_sha" ] && before_available=true
echo "before-sha=$before_sha" >> "$GITHUB_OUTPUT"
echo "before-sha-available=$before_available" >> "$GITHUB_OUTPUT"

after_sha=""
after_available=false
if git fetch origin "+refs/heads/$branch:refs/remotes/origin/$branch" 2>/dev/null; then
  after_sha="$(git rev-parse "refs/remotes/origin/$branch" 2>/dev/null)" || after_sha=""
  [ -n "$after_sha" ] && after_available=true
fi
echo "after-sha=$after_sha" >> "$GITHUB_OUTPUT"
echo "after-sha-available=$after_available" >> "$GITHUB_OUTPUT"

commits=""
commits_available=false
if [ "$before_available" = "true" ] && [ "$after_available" = "true" ]; then
  commits="$(git rev-list --count "$before_sha..$after_sha" 2>/dev/null)" || commits=""
  [ -n "$commits" ] && commits_available=true
fi
echo "commits=$commits" >> "$GITHUB_OUTPUT"
echo "commits-available=$commits_available" >> "$GITHUB_OUTPUT"
"""


def _sh(script, cwd):
    proc = subprocess.run([BASH, "-c", script], cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        sys.exit(f"::error::harness could not seed a git workspace for "
                 f"the branch-advance regression case: "
                 f"{proc.stdout}{proc.stderr}")
    return proc.stdout


def _make_branch_advance_repo(root):
    """A bare remote + clone with a branch two commits ahead of an earlier
    'before' point -- real git state for both the composite and the frozen
    pre-refactor script to fetch/rev-list against (mirrors verify-branch-
    drift-sha-baseline.py's make_repo discipline)."""
    work = tempfile.mkdtemp(dir=root)
    remote = os.path.join(work, "remote.git")
    repo = os.path.join(work, "repo")
    setup = f"""
set -e
git init --bare -q -b main '{remote}'
git clone -q '{remote}' '{repo}'
cd '{repo}'
git config user.email harness@example.invalid
git config user.name harness
echo root > README.md
git add -A
git commit -q -m 'seed main'
git checkout -q -b branch-advance-fixture
echo one >> README.md
git commit -q -am 'before point'
before="$(git rev-parse HEAD)"
git push -q -u origin branch-advance-fixture
echo two >> README.md
git commit -q -am 'after point one'
echo three >> README.md
git commit -q -am 'after point two'
git push -q origin branch-advance-fixture
after="$(git rev-parse HEAD)"
echo "BEFORE=$before"
echo "AFTER=$after"
"""
    out = _sh(setup, work)
    before = after = ""
    for line in out.splitlines():
        if line.startswith("BEFORE="):
            before = line[len("BEFORE="):]
        elif line.startswith("AFTER="):
            after = line[len("AFTER="):]
    return repo, work, before, after


def case_branch_advance_composite_matches_pre_refactor_inline_bash():
    """FR-011's regression proof (T002/T003/T004): the new
    wing-commander-branch-advance composite, run standalone against a real
    git fixture, produces byte-identical after-sha/commits outputs to
    implement.yml's pre-refactor inline bash (frozen above) for the same
    branch/before-sha inputs -- proving the extraction moved the logic
    without changing any value implement.yml records."""
    case = "branch-advance composite matches pre-refactor inline bash"
    root = tempfile.mkdtemp(prefix="wc-branch-advance-regression-")
    try:
        repo, _work, before, after = _make_branch_advance_repo(root)
        if not before or not after:
            fail(case, f"harness could not resolve before/after SHAs from "
                       f"its own fixture setup (before={before!r} "
                       f"after={after!r})")
            return

        new_script = find_step(BRANCH_ADVANCE_ACTION,
                               BRANCH_ADVANCE_STEP_NAME)["run"]
        new_rc, new_out, new_outputs, _s = run_step(
            BASH, new_script, repo,
            {"BRANCH": "branch-advance-fixture", "BEFORE_SHA": before,
             "BEFORE_AVAILABLE": "true"}, repo)
        if new_rc != 0:
            fail(case, f"composite exited {new_rc}: {new_out.strip()[:300]}")
            return

        old_rc, old_out, old_outputs, _s2 = run_step(
            BASH, PRE_REFACTOR_BRANCH_ADVANCE_SCRIPT, repo,
            {"SLUG": "advance-fixture", "SPEC_PREFIX": "branch-",
             "BASE_SHA": before}, repo)
        if old_rc != 0:
            fail(case, f"pre-refactor script exited {old_rc}: "
                       f"{old_out.strip()[:300]}")
            return

        for key in ("after-sha", "after-sha-available", "commits",
                    "commits-available"):
            if new_outputs.get(key) != old_outputs.get(key):
                fail(case, f"{key}: composite produced "
                           f"{new_outputs.get(key)!r}, pre-refactor inline "
                           f"bash produced {old_outputs.get(key)!r} -- the "
                           f"extraction (T002/T003) changed a recorded "
                           f"value")
        if new_outputs.get("after-sha") != after:
            fail(case, f"after-sha = {new_outputs.get('after-sha')!r}, "
                       f"expected the fixture's own pushed tip {after!r}")
        if new_outputs.get("commits") != "2":
            fail(case, f"commits = {new_outputs.get('commits')!r}, expected "
                       f"'2' (the two commits pushed after the before-sha "
                       f"point)")
        note(f"wing-commander-branch-advance produced "
             f"after-sha={new_outputs.get('after-sha')!r} "
             f"commits={new_outputs.get('commits')!r}, byte-identical to "
             f"implement.yml's pre-refactor inline bash for the same "
             f"inputs")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def case_branch_advance_availability_follows_contract_or_rule():
    """metrics-record-schema-delta.md / data-model.md: branch_advance.
    available is true iff branch is non-empty AND (before-sha-available OR
    after-sha-available) — an AND of the two would null the group, and the
    branch along with it, whenever only one point resolved (maintainer
    review of #354). Runs the real composite over each state the
    valid-branch-advance-before-unavailable/after-unavailable/both-
    unavailable fixtures describe, covering the emission side those
    static fixtures alone do not exercise."""
    case = "branch_advance availability follows the contract's OR rule"
    scenarios = [
        ("before only available", {
            "BRANCH": "spec/050-branch-drift-sha-baseline",
            "BEFORE_SHA": "", "BEFORE_SHA_AVAILABLE": "false",
            "AFTER_SHA": "b" * 40, "AFTER_SHA_AVAILABLE": "true",
            "COMMITS": "", "COMMITS_AVAILABLE": "false"},
         {"available": True, "branch": "spec/050-branch-drift-sha-baseline",
          "before_sha": None, "before_available": False,
          "after_sha": "b" * 40, "after_available": True,
          "commits": None, "commits_available": False}),
        ("after only available", {
            "BRANCH": "spec/050-branch-drift-sha-baseline",
            "BEFORE_SHA": "a" * 40, "BEFORE_SHA_AVAILABLE": "true",
            "AFTER_SHA": "", "AFTER_SHA_AVAILABLE": "false",
            "COMMITS": "", "COMMITS_AVAILABLE": "false"},
         {"available": True, "branch": "spec/050-branch-drift-sha-baseline",
          "before_sha": "a" * 40, "before_available": True,
          "after_sha": None, "after_available": False,
          "commits": None, "commits_available": False}),
        ("both unavailable", {
            "BRANCH": "spec/050-branch-drift-sha-baseline",
            "BEFORE_SHA": "", "BEFORE_SHA_AVAILABLE": "false",
            "AFTER_SHA": "", "AFTER_SHA_AVAILABLE": "false",
            "COMMITS": "", "COMMITS_AVAILABLE": "false"},
         {"available": False, "branch": None,
          "before_sha": None, "before_available": False,
          "after_sha": None, "after_available": False,
          "commits": None, "commits_available": False}),
    ]
    any_failed = False
    for label, env_over, want in scenarios:
        tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
        try:
            run_env = dict(env_over)
            run_env.update({"STEP_INDEX": "3", "RUN_LABEL": "branch advance"})
            rc, _outputs, _summary, record, output = run_case(
                tmp, missing=True, env_over=run_env)
            if rc != 0:
                fail(case, f"{label}: exited {rc}: {output.strip()[:300]}")
                any_failed = True
                continue
            if record is None:
                fail(case, f"{label}: record-path was not written")
                any_failed = True
                continue
            ba = record.get("branch_advance") or {}
            if ba != want:
                fail(case, f"{label}: branch_advance = {ba!r}, want "
                           f"{want!r} (available must follow branch "
                           f"non-empty AND (before-available OR "
                           f"after-available), never AND)")
                any_failed = True
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if not any_failed:
        note("branch_advance.available correctly follows the OR rule "
             "across before-only, after-only, and both-unavailable "
             "inputs, matching the valid-branch-advance-before-"
             "unavailable/after-unavailable fixtures (available:true, "
             "branch kept)")


def case_plan_tasks_branch_advance_call_sites_emit_conforming_records():
    """T007/T008 (contracts/gate-coverage-068.md assertions 2-3): plan.yml's
    and tasks.yml's own new "Agent run metrics summary (branch advance)"
    call sites -- an auto-mode-shaped invocation (stage: plan, a persistent
    spec/<slug> branch) and a pr-mode-shaped one (stage: tasks, a review
    tasks/<slug> branch) -- each with an intentionally-absent transcript
    path and fully populated branch/before-sha/after-sha/commits inputs,
    produce a record with record_available: false and branch_advance
    matching those inputs verbatim."""
    case = "plan/tasks branch-advance call sites emit conforming records"
    scenarios = [
        ("plan (auto mode)", "plan", {
            "BRANCH": "spec/068-plan-tasks-branch-advance",
            "BEFORE_SHA": "a" * 40, "BEFORE_SHA_AVAILABLE": "true",
            "AFTER_SHA": "a" * 40, "AFTER_SHA_AVAILABLE": "true",
            "COMMITS": "0", "COMMITS_AVAILABLE": "true"}),
        ("tasks (pr mode)", "tasks", {
            "BRANCH": "tasks/068-plan-tasks-branch-advance",
            "BEFORE_SHA": "b" * 40, "BEFORE_SHA_AVAILABLE": "true",
            "AFTER_SHA": "c" * 40, "AFTER_SHA_AVAILABLE": "true",
            "COMMITS": "4", "COMMITS_AVAILABLE": "true"}),
    ]
    any_failed = False
    for label, stage, ba_env in scenarios:
        tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
        try:
            env_over = dict(ba_env)
            env_over.update({"STAGE": stage, "STEP_INDEX": "1",
                             "RUN_LABEL": "branch advance"})
            rc, _outputs, _summary, record, output = run_case(
                tmp, missing=True, env_over=env_over)
            if rc != 0:
                fail(case, f"{label}: exited {rc}: {output.strip()[:300]}")
                any_failed = True
                continue
            if record is None:
                fail(case, f"{label}: record-path was not written")
                any_failed = True
                continue
            validate_schema(f"{case} ({label})", record)
            if record.get("record_available") is not False:
                fail(case, f"{label}: expected record_available: false "
                           f"(absent transcript), got "
                           f"{record.get('record_available')!r}")
                any_failed = True
            want_ba = {
                "available": True, "branch": ba_env["BRANCH"],
                "before_sha": ba_env["BEFORE_SHA"], "before_available": True,
                "after_sha": ba_env["AFTER_SHA"], "after_available": True,
                "commits": int(ba_env["COMMITS"]), "commits_available": True,
            }
            ba = record.get("branch_advance") or {}
            if ba != want_ba:
                fail(case, f"{label}: branch_advance = {ba!r}, want "
                           f"{want_ba!r}")
                any_failed = True
            if record.get("stage") != stage:
                fail(case, f"{label}: stage = {record.get('stage')!r}, "
                           f"expected {stage!r}")
                any_failed = True
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if not any_failed:
        note("plan's and tasks's own branch-advance call sites each "
             "produce record_available: false with branch_advance matching "
             "their inputs verbatim")


def case_spec_identity_is_own_recorded_verbatim():
    """specs/099-name-free-stage-identity T010: the required
    spec-identity-is-own input lands in the rendered record's
    spec.identity_is_own field verbatim, for both 'true' (the six
    single-spec stages) and 'false' (every other stage that emits a
    record) — contracts/spec-identity-declaration.md Rule 2."""
    case = "spec.identity_is_own recorded verbatim"
    any_failed = False
    for value, want in (("true", True), ("false", False)):
        tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
        try:
            rc, _outputs, _summary, record, output = run_case(
                tmp, records=healthy_transcript(main=3),
                env_over={"SPEC_IDENTITY_IS_OWN": value})
            if rc != 0:
                fail(case, f"spec-identity-is-own={value!r}: exited {rc}: "
                           f"{output.strip()[:300]}")
                any_failed = True
                continue
            if record is None:
                fail(case, f"spec-identity-is-own={value!r}: record-path "
                           f"was not written")
                any_failed = True
                continue
            validate_schema(f"{case} ({value})", record)
            got = record.get("spec", {}).get("identity_is_own")
            if got is not want:
                fail(case, f"spec-identity-is-own={value!r}: expected "
                           f"record.spec.identity_is_own={want!r}, got "
                           f"{got!r}")
                any_failed = True
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    if not any_failed:
        note("spec-identity-is-own 'true' and 'false' each land in "
             "record.spec.identity_is_own verbatim")


def case_multi_model_record_tokens_sum_across_per_model():
    """A run that used two models (the watchdog diagnose site: an opus
    main loop plus a haiku helper) carries BOTH in `.modelUsage`, but the
    result record's flat `.usage` holds only the main model's counts. The
    record shipped copying `.usage` into `tokens.*` verbatim, so every
    multi-model record failed contracts/metrics-record-schema.md's sum
    invariant (spec.md acceptance scenario 2: "its entries sum to the
    record's own token and cost totals") and the persist collector
    rejected it with only a warning — persist run 34311334476 rejected
    34311229932:diagnose:0 exactly this way (tokens.input 4 against a
    per_model sum of 2608). The transcript below mirrors that run's
    shape; validate_schema() applies the real invariant."""
    case = "multi-model transcript sums tokens across per_model"
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
    try:
        transcript = healthy_transcript(main=2)
        transcript[-1].update({
            "total_cost_usd": 0.248365,
            "usage": {"input_tokens": 4, "output_tokens": 620,
                      "cache_read_input_tokens": 21682,
                      "cache_creation_input_tokens": 21930},
            "modelUsage": {
                "claude-haiku-4-5": {
                    "inputTokens": 2604, "outputTokens": 20,
                    "cacheReadInputTokens": 0, "cacheCreationInputTokens": 0,
                    "costUSD": 0.002704},
                "claude-opus-5": {
                    "inputTokens": 4, "outputTokens": 620,
                    "cacheReadInputTokens": 21682,
                    "cacheCreationInputTokens": 21930,
                    "costUSD": 0.245661}}})
        rc, _outputs, summary, record, output = run_case(
            tmp, records=transcript, env_over={"MODEL": "claude-opus-5"})
        if rc != 0:
            fail(case, f"exited {rc}: {output.strip()[:300]}")
            return
        if record is None:
            fail(case, "record-path was not written")
            return
        validate_schema(case, record)
        per_model = record.get("per_model") or []
        if len(per_model) != 2 or record.get("per_model_available") is not True:
            fail(case, f"expected two per_model entries, got {per_model!r}")
            return
        want = {"input": 2608, "output": 640, "cache_read": 21682,
                "cache_creation": 21930}
        got = {k: record.get("tokens", {}).get(k) for k in want}
        if got != want or record.get("tokens", {}).get("available") is not True:
            fail(case, f"tokens.* must be the sum across per_model, got "
                       f"{got!r} (available={record.get('tokens', {}).get('available')!r}), "
                       f"want {want!r} — a record copying the main model's "
                       f".usage alone fails the schema's sum invariant and "
                       f"is rejected by the persist collector")
            return
        # FR-004 / acceptance scenario 3: the rendered table's Tokens cell
        # and the record derive from ONE extraction. Pin the agreement in
        # fmt_tokens' own format so the cell cannot quietly go back to
        # rendering `.usage` (main model only) while the record sums.
        tok = record["tokens"]
        want_cell = "{0} (in {1}, out {2}, cache {3})".format(
            tok["input"] + tok["output"] + tok["cache_creation"] + tok["cache_read"],
            tok["input"], tok["output"], tok["cache_creation"] + tok["cache_read"])
        if f"| {want_cell} |" not in summary:
            fail(case, f"the rendered Tokens cell must equal the record's "
                       f"tokens.* ({want_cell!r}) — the record and the step "
                       f"summary disagreed about the same run (FR-004). "
                       f"Summary was: {summary.strip()[:400]!r}")
            return
        note("a two-model transcript produces a record whose tokens.* equal "
             "the per_model sums, so the collector's sum invariant holds, "
             "and the rendered Tokens cell shows those same totals")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_refusal_flag_follows_terminal_stop_reason():
    """Spec 110 trial-record contract: `refusal` is true iff the terminal
    result carries stop_reason "refusal", and false on an ordinary run."""
    case = "refusal flag follows the terminal stop_reason"
    for stop_reason, want in (("refusal", True), ("end_turn", False)):
        tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
        try:
            transcript = healthy_transcript(main=2)
            transcript[-1]["stop_reason"] = stop_reason
            rc, _outputs, _summary, record, output = run_case(
                tmp, records=transcript, env_over={"MODEL": "claude-haiku-5-5"})
            if rc != 0 or record is None:
                fail(case, f"exited {rc}: {output.strip()[:300]}")
                return
            if record.get("refusal") is not want:
                fail(case, f"stop_reason {stop_reason!r} must give "
                           f"refusal={want}, got {record.get('refusal')!r}")
                return
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    note("the record's refusal flag is true only for a terminal "
         "stop_reason of refusal")


# --- permission_denials (contracts/metrics-record-schema.md) -------------
# Text that must never reach a record: it stands in for a denied command
# and a denied tool's input, which the transcript carries and the
# persisted record must not.
DENIAL_MARKER_CMD = "wc-denial-marker-command-text"
DENIAL_MARKER_PATH = "wc-denial-marker-input-path"


def _denials_record(case, denials, drop_key=False):
    """Run the shipped step on a healthy transcript whose result record
    carries `denials` as its permission_denials list (or no list at all
    when drop_key). -> the written record, or None after a fail()."""
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
    try:
        transcript = healthy_transcript(main=3)
        if drop_key:
            transcript[-1].pop("permission_denials", None)
        else:
            transcript[-1]["permission_denials"] = denials
        rc, outputs, _summary, record, output = run_case(tmp, records=transcript)
        if rc != 0 or record is None:
            fail(case, f"exited {rc}: {output.strip()[:300]}")
            return None
        validate_schema(case, record)
        if outputs.get("record-json") and \
                json.loads(outputs["record-json"]) != record:
            fail(case, "record-json output differs from the written record")
        return record
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_permission_denials_counted_by_tool_class():
    """One entry of the result record's permission_denials list is one
    refusal; the record keeps the total and per-class counts, and none of
    the transcript's command or input text."""
    case = "permission_denials counted by tool class"
    denials = [
        {"tool_name": "Bash", "tool_use_id": "t1",
         "tool_input": {"command": DENIAL_MARKER_CMD, "description": "x"}},
        {"tool_name": "Bash", "tool_use_id": "t2",
         "tool_input": {"command": DENIAL_MARKER_CMD + "-2"}},
        {"tool_name": "Edit", "tool_use_id": "t3",
         "tool_input": {"file_path": DENIAL_MARKER_PATH}},
        {"tool_name": "mcp__github_comment__update", "tool_use_id": "t4"},
        {"tool_name": DENIAL_MARKER_CMD, "tool_use_id": "t5"},
        "not-an-object",
    ]
    record = _denials_record(case, denials)
    if record is None:
        return
    want = {"available": True, "total": 6,
            "by_tool": {"Bash": 2, "Edit": 1, "mcp": 1, "other": 2}}
    if record.get("permission_denials") != want:
        fail(case, f"permission_denials = {record.get('permission_denials')!r}, "
                   f"want {want!r}")
    text = json.dumps(record)
    for marker in (DENIAL_MARKER_CMD, DENIAL_MARKER_PATH):
        if marker in text:
            fail(case, f"transcript text {marker!r} reached the record; it "
                       f"may hold only counts and fixed tool classes")
    note("permission_denials keeps counts per fixed tool class and no "
         "transcript text")


def case_permission_denials_empty_list_is_zero():
    case = "permission_denials: an empty list is zero, available"
    record = _denials_record(case, [])
    if record is None:
        return
    want = {"available": True, "total": 0, "by_tool": {}}
    if record.get("permission_denials") != want:
        fail(case, f"permission_denials = {record.get('permission_denials')!r}, "
                   f"want {want!r}")


def case_permission_denials_missing_list_is_unavailable():
    """No list, or no readable transcript, must never read as zero."""
    case = "permission_denials: no list is unavailable, never zero"
    want = {"available": False, "total": None, "by_tool": None}
    for label, denials, drop_key in (
            ("result record without the list", None, True),
            ("list of the wrong type", {"Bash": 1}, False)):
        record = _denials_record(case, denials, drop_key=drop_key)
        if record is None:
            return
        if record.get("permission_denials") != want:
            fail(case, f"{label}: permission_denials = "
                       f"{record.get('permission_denials')!r}, want {want!r}")
    tmp = tempfile.mkdtemp(prefix="wc-metrics-record-")
    try:
        rc, _o, _s, record, output = run_case(tmp, missing=True)
        if rc != 0 or record is None:
            fail(case, f"missing transcript: exited {rc}: {output.strip()[:300]}")
            return
        if record.get("permission_denials") != want:
            fail(case, f"missing transcript: permission_denials = "
                       f"{record.get('permission_denials')!r}, want {want!r}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# The board loop's writer agents leave no transcript artifact, so their
# per-agent record is the only measure of their refused calls: each must
# be written to its own path and uploaded under a metrics-record name the
# sweep collects, with a step-index no other record in its job uses
# (persist deduplicates on record_key).
BOARD_LOOP = ".github/workflows/board-loop.yml"
BOARD_WRITER_RECORDS = (("fix-agent", "fixer"), ("review", "review-fixup"))


def case_board_loop_writer_records_are_uploaded():
    case = "board-loop writer agents' records are uploaded"
    doc = _workflow_docs(case).get(BOARD_LOOP)
    if not doc:
        fail(case, f"{BOARD_LOOP} is missing or unparseable")
        return
    for job_key, label in BOARD_WRITER_RECORDS:
        steps = ((doc.get("jobs") or {}).get(job_key) or {}).get("steps") or []
        calls = [(i, st) for i, st in enumerate(steps)
                 if "wing-commander-metrics-summary" in str(st.get("uses", ""))]
        mine = [(i, st) for i, st in calls
                if (st.get("with") or {}).get("run-label") == label]
        if len(mine) != 1:
            fail(case, f"{job_key}: expected one metrics-summary call with "
                       f"run-label {label!r}, found {len(mine)}")
            continue
        idx, step = mine[0]
        w = step.get("with") or {}
        path = str(w.get("record-path", "")).strip()
        if not path or path.endswith("/wing-commander-metrics-record.json"):
            fail(case, f"{job_key}/{label}: record-path must be the call's "
                       f"own file, got {path!r}")
            continue
        own_index = str(w.get("step-index", "0"))
        others = [str((st.get("with") or {}).get("step-index", "0"))
                  for i, st in calls if i != idx]
        if own_index in others:
            fail(case, f"{job_key}/{label}: step-index {own_index} is also "
                       f"used by another record in the job, so the two "
                       f"record_keys collide")
        uploads = [st for st in steps[idx + 1:]
                   if str(st.get("uses", "")).startswith("actions/upload-artifact")
                   and str((st.get("with") or {}).get("path", "")).strip() == path]
        if not uploads:
            fail(case, f"{job_key}/{label}: no upload-artifact step after the "
                       f"call uploads {path}")
            continue
        name = str((uploads[0].get("with") or {}).get("name", ""))
        if not name.startswith("metrics-record"):
            fail(case, f"{job_key}/{label}: the upload is named {name!r}; the "
                       f"metrics sweep collects only metrics-record* names")
        if "always()" not in str(uploads[0].get("if", "")):
            fail(case, f"{job_key}/{label}: the upload must run after a "
                       f"failed agent step too (always())")
    note("the board loop uploads its fixer and review-fixup records")


# An agent step that ends before its first transcript write is 'failure',
# not 'skipped', so a reader of the default transcript path after it reads
# whatever an earlier agent step in the same job left there. An uploaded
# per-agent record is persisted, so in a job where another agent step ran
# first, the file must be cleared before the record's own agent runs,
# under that agent's own guard (implement.yml's progress composer does
# this): the record then measures its own agent or reads as unavailable.
DEFAULT_TRANSCRIPT = "${{ runner.temp }}/claude-execution-output.json"
DEFAULT_RECORD = "${{ runner.temp }}/wing-commander-metrics-record.json"
AGENT_ACTION = "anthropics/claude-code-action"


def _norm_if(value):
    return " ".join(str(value or "").split())


def stale_transcript_reads(doc):
    """-> (flagged, checked): flagged lists (job, run-label) for each
    uploaded per-agent record reading the default transcript path whose own
    agent step follows another agent step in its job with no step between
    them that removes the file under the record's agent's own `if:`;
    checked counts the records that needed such a step."""
    flagged, checked = [], 0
    for job_key, job in ((doc or {}).get("jobs") or {}).items():
        steps = (job or {}).get("steps") or []
        agents = [i for i, st in enumerate(steps)
                  if str(st.get("uses", "")).startswith(AGENT_ACTION)]
        for m, st in enumerate(steps):
            if "wing-commander-metrics-summary" not in str(st.get("uses", "")):
                continue
            w = st.get("with") or {}
            if str(w.get("transcript-path", DEFAULT_TRANSCRIPT)).strip() \
                    != DEFAULT_TRANSCRIPT:
                continue
            path = str(w.get("record-path", DEFAULT_RECORD)).strip()
            uploaded = any(
                str(u.get("uses", "")).startswith("actions/upload-artifact")
                and str((u.get("with") or {}).get("path", "")).strip() == path
                and str((u.get("with") or {}).get("name", "")).startswith(
                    "metrics-record")
                for u in steps[m + 1:])
            before = [a for a in agents if a < m]
            if not uploaded or len(before) < 2:
                continue
            own, prev = before[-1], before[-2]
            checked += 1
            guard = _norm_if(steps[own].get("if"))
            cleared = any(
                "claude-execution-output.json" in str(s.get("run", ""))
                and re.search(r"\b(rm|mv)\b", str(s.get("run", "")))
                and _norm_if(s.get("if")) == guard
                for s in steps[prev + 1:own])
            if not cleared:
                flagged.append((job_key, str(w.get("run-label", ""))))
    return flagged, checked


def case_uploaded_agent_records_read_only_their_own_transcript():
    case = "an uploaded agent record reads only its own agent's transcript"
    # The detector must flag the shape it exists for, or a green pass over
    # the workflows below means nothing.
    synthetic = {"jobs": {"j": {"steps": [
        {"uses": AGENT_ACTION + "@v1", "if": "a"},
        {"uses": AGENT_ACTION + "@v1", "if": "b"},
        {"uses": "./x/wing-commander-metrics-summary",
         "with": {"run-label": "second", "record-path": "r.json"}},
        {"uses": "actions/upload-artifact@v6",
         "with": {"name": "metrics-record-second", "path": "r.json"}}]}}}
    if stale_transcript_reads(synthetic) != ([("j", "second")], 1):
        fail(case, "the detector no longer flags a second agent's uploaded "
                   "record with no step clearing the first agent's "
                   "transcript")
    # The board loop only: plan.yml and tasks.yml run their two agent steps
    # in exclusive modes, and watchdog.yml's shadow clears the file under
    # its preparation step's own guard, which a comparison of if: text
    # cannot decide.
    doc = _workflow_docs(case).get(BOARD_LOOP)
    if not doc:
        fail(case, f"{BOARD_LOOP} is missing or unparseable")
        return
    flagged, checked = stale_transcript_reads(doc)
    for job_key, label in flagged:
        fail(case, f"{BOARD_LOOP}: job {job_key!r}, record {label!r}: an "
                   f"earlier agent step's transcript is still at "
                   f"{DEFAULT_TRANSCRIPT} when this record's agent runs; a "
                   f"step between the two agents must remove it under the "
                   f"agent's own if:, or an agent that ends before writing "
                   f"its own is measured as the earlier one")
    if checked == 0:
        fail(case, "no uploaded agent record follows a second agent step "
                   "in its job; the board loop's review-fixup record does, "
                   "so the scan has stopped finding it")
    note(f"{checked} uploaded board-loop agent record(s) after a second "
         f"agent step read only their own agent's transcript")


def _cost_line_formatter_hits(sources):
    """The paths in {path: text} that carry a copy of the cost-line formatter."""
    return [path for path, text in sorted(sources.items())
            if "def usd(" in text or "costpart" in text]


def case_moved_step_bodies_are_scanned():
    """A workflow step body that moved into a step script
    (.github/scripts/board-loop-steps/*.sh, to keep board-loop.yml under
    GitHub's size limit) is still that workflow's text to the single-home
    scans above: a formatter or retired-report copy pasted there is found
    in the workflow that calls it."""
    case = "moved step bodies are scanned"
    with tempfile.TemporaryDirectory() as tmp:
        steps_dir = os.path.join(tmp, ".github", "scripts", "board-loop-steps")
        wf_dir = os.path.join(tmp, ".github", "workflows")
        os.makedirs(steps_dir)
        os.makedirs(wf_dir)
        with open(os.path.join(steps_dir, "x-moved.sh"), "w", encoding="utf-8") as fh:
            fh.write("costpart=\"$(jq -r '.total_cost_usd' r.json)\"\n"
                     "echo 'Report cost of an auto-mode hand-off'\n")
        path = os.path.join(wf_dir, "moved.yml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("on: push\njobs:\n  x:\n    runs-on: ubuntu-latest\n"
                     "    steps:\n      - id: moved\n"
                     "        run: bash -e .github/scripts/board-loop-steps/x-moved.sh\n")
        text = _read_workflow(path)
        if _cost_line_formatter_hits({path: text}) != [path]:
            fail(case, "a cost-line formatter copy in a moved step body is not "
                       "found in the workflow that calls it")
        elif not _cost_report_single_home_hits(case, {path: text}):
            fail(case, "a retired cost-report step name in a moved step body is "
                       "not found in the workflow that calls it")
        else:
            note("a paste in a moved step body is found in its workflow")


def case_cost_line_formatter_has_exactly_one_home():
    """The 12-site paste this gate's docstring describes must not creep
    back: a workflow or composite action needing the cost line consumes
    the composite's cost-line output (plus its own one-line fallback for
    the action-never-ran case), never a copy of the jq formatter.

    Scans .github/workflows/*.yml AND every composite action.yml/action.yaml
    plus *.sh/*.py under .github/actions/ — the latter being CLAUDE.md's
    prescribed home for shared shell/jq, so the likeliest paste target —
    excluding only the canonical home (ACTION) itself."""
    case = "cost-line formatter single home"
    hits = _cost_line_formatter_hits(_workflow_texts())

    def scan(path, text):
        hits.extend(_cost_line_formatter_hits({path: text}))

    actions_dir = ".github/actions"
    canonical = os.path.normpath(ACTION)
    for root, _dirs, files in os.walk(actions_dir):
        for name in sorted(files):
            if name in ("action.yml", "action.yaml") or \
                    name.endswith((".sh", ".py")):
                path = os.path.join(root, name)
                if os.path.normpath(path) == canonical:
                    continue
                with open(path, encoding="utf-8") as fh:
                    scan(path, fh.read())

    if hits:
        fail(case, "the per-run cost-line formatter's only home is "
                   f"{ACTION} (its cost-line output); a copy pasted into a "
                   "workflow or composite action drifts silently the next "
                   "time the formatter changes. Found in: " + ", ".join(hits))
    else:
        note("no workflow or composite action carries a copy of the "
             "cost-line formatter; all consume the composite's cost-line "
             "output")


def _iter_steps(doc):
    """Every step of a workflow doc (`jobs.*.steps`) or a composite action
    doc (`runs.steps`) — one walk, so a copy pasted into either shape is
    seen the same way."""
    if not isinstance(doc, dict):
        return
    for job in (doc.get("jobs") or {}).values():
        for step in ((job or {}).get("steps") or []):
            if isinstance(step, dict):
                yield step
    runs = doc.get("runs")
    if isinstance(runs, dict):
        for step in (runs.get("steps") or []):
            if isinstance(step, dict):
                yield step


def _cost_report_single_home_hits(case, sources):
    """Scan {path: text} for copies of the uniform cost report.

    Split out from the case below so the self-test fixtures at the end of
    that case can feed this the synthetic snippets Constitution VIII wants
    behind every failure branch — a single-home check that has never been
    shown rejecting a paste is a check nobody has proven can fail.

    Two rules:

      (a) The retired step names, anywhere. Those two steps ARE the paste
          this feature retired (#366 once, #377 twice); their names
          reappearing means a fourth copy is being grown.

      (b) In a workflow or composite that has ADOPTED the report, any OTHER
          step consuming the workflow-local `cost-line` output. In an
          adopting file the report is the cost line's only consumer, so a
          second one — a `wing-commander-callout` body, a `gh issue comment`
          body, a step appending it to a questionnaire — is a double-post
          (FR-002a/FR-003), which is what the retired copies did.

    Rule (b) is deliberately keyed on adoption rather than applied to every
    workflow: the stages outside this feature's scope (finalize, rebase,
    cleanup, implement) still embed their cost line in their own callouts,
    and flagging them here would fail the gate over work the spec did not
    ask for. Keying on adoption makes the rule self-extending instead —
    each of those files comes under it the day it starts calling the
    composite, with nobody remembering to add it to a list.
    """
    hits = []
    for path, text in sorted(sources.items()):
        for retired in RETIRED_REPORT_STEPS:
            if retired in text:
                hits.append(f"{path} (carries the retired step {retired!r})")
        try:
            doc = yaml.safe_load(text) or {}
        except yaml.YAMLError as exc:
            fail(case, f"{path}: could not parse as YAML ({exc}) -- cannot "
                       f"confirm it holds no copy of the cost report, so "
                       f"this gate fails rather than silently dropping the "
                       f"file from coverage.")
            continue
        steps = list(_iter_steps(doc))
        if not any(COST_REPORT_ACTION in str(s.get("uses") or "")
                   for s in steps):
            continue
        for step in steps:
            if COST_REPORT_ACTION in str(step.get("uses") or ""):
                continue
            if COST_LINE_REF in yaml.safe_dump(step, default_flow_style=False):
                hits.append(f"{path} (step {step.get('name')!r} consumes "
                            f"{COST_LINE_REF} outside the report)")
    return hits


def case_cost_report_has_exactly_one_home():
    """FR-010a's sibling to the formatter check above: the uniform per-stage
    cost report is defined once, in
    .github/actions/wing-commander-cost-report, and every stage calls it
    rather than growing its own copy.

    Scans the same walk the formatter check does — every
    .github/workflows/*.yml plus every composite action file under
    .github/actions/ — excluding only the canonical home itself. See
    _cost_report_single_home_hits for the two rules and why the second is
    scoped to files that have adopted the report.
    """
    case = "cost report single home"
    sources = dict(_workflow_texts())

    actions_dir = ".github/actions"
    canonical_dir = os.path.normpath(
        os.path.join(actions_dir, COST_REPORT_ACTION))
    for root, _dirs, files in os.walk(actions_dir):
        if os.path.normpath(root) == canonical_dir:
            continue
        for name in sorted(files):
            if name in ("action.yml", "action.yaml"):
                path = os.path.join(root, name)
                with open(path, encoding="utf-8") as fh:
                    sources[path] = fh.read()

    hits = _cost_report_single_home_hits(case, sources)
    if hits:
        fail(case, "the per-stage cost report's only home is "
                   f".github/actions/{COST_REPORT_ACTION} (called as "
                   "`Report run cost`); a copy pasted into a workflow or "
                   "composite action drifts silently the next time the "
                   "report changes, and double-posts the cost of every run "
                   "that fires both. Found in: " + ", ".join(hits))
    else:
        note("no workflow or composite action carries a copy of the "
             f"cost report; every call site uses {COST_REPORT_ACTION}")

    # The fixtures: this check must be shown rejecting a paste, or its
    # green verdict above is indistinguishable from a scan that matches
    # nothing any more (Constitution VIII).
    pasted = {"synthetic-pasted-report.yml": PASTED_REPORT_FIXTURE}
    if not _cost_report_single_home_hits(case, pasted):
        fail(case, "the single-home scan did not reject a synthetic "
                   "workflow carrying a pasted copy of the retired report "
                   "shape, so its verdict on the real tree proves nothing. "
                   "Fix the scan, not the fixture.")
    clean = {"synthetic-clean-report.yml": CLEAN_REPORT_FIXTURE}
    residual = _cost_report_single_home_hits(case, clean)
    if residual:
        fail(case, "the single-home scan rejected a synthetic workflow that "
                   "calls the shared report correctly and consumes the cost "
                   f"line nowhere else: {residual}. A check that fails on "
                   "the shape it is asking for teaches call sites to work "
                   "around it.")


# A workflow that calls the shared report AND keeps a second cost statement
# alongside it: the retired #377 step by name, and a callout body embedding
# the same cost line the report already posts.
PASTED_REPORT_FIXTURE = """\
name: synthetic stage
on: workflow_call
jobs:
  stage:
    runs-on: ubuntu-latest
    steps:
      - name: Report run cost
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-cost-report
        with:
          cost-line: ${{ steps.cost-line.outputs.line }}
          stage-label: Synthetic
      - name: Report cost of an auto-mode hand-off
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-callout
        with:
          kind: info
          body: ${{ steps.cost-line.outputs.line }}
"""

# The same workflow done right: one report, and no other consumer of the
# cost line. Proves the fixture above is rejected for what it carries
# rather than for being synthetic.
CLEAN_REPORT_FIXTURE = """\
name: synthetic stage
on: workflow_call
jobs:
  stage:
    runs-on: ubuntu-latest
    steps:
      - name: Report run cost
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-cost-report
        with:
          cost-line: ${{ steps.cost-line.outputs.line }}
          stage-label: Synthetic
      - name: Announce spec PR ready for review
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-callout
        with:
          kind: action
          pr-url: https://example.invalid/pr/1
"""


def case_container_pipefail_steps_pin_shell_bash():
    """Every `run:` step in a caller-supplied-container job whose body
    calls `set ... pipefail` must declare `shell: bash` (directly, or via
    a job- or workflow-level `defaults: run: shell:`) -- see the module
    docstring for the "Illegal option -o pipefail" failure this prevents
    and why the check is scoped to the general pipefail-bearing class
    rather than to steps named "Compute cost line" (the version of this
    check PR #293 shipped first).

    Shell precedence and the caller-supplied-container test both come from
    wc_shell_pin -- shared with the container-shell-safety skill's
    unpinned-container-steps.py so the two cannot independently drift on
    what "covered" or "caller-supplied" means (a step's own `shell:`
    always wins over its job's `defaults:`, which wins over the
    workflow's, never an OR of all three).

    Scoped to every workflow in the repo -- see the module docstring for
    the watchdog.yml / auto-update-spec-kit.yml follow-up that closed the
    last exclusions."""
    case = "container-bound pipefail steps pin shell: bash"
    docs = _workflow_docs(case)
    covered = 0
    missing = []
    for path, doc in sorted(docs.items()):
        if doc is None:
            continue
        for job in (doc.get("jobs") or {}).values():
            job = job or {}
            if not is_container_bound(job):
                continue
            for step in job.get("steps") or []:
                step = step or {}
                run = step.get("run")
                if not run or not PIPEFAIL_RE.search(str(run)):
                    continue
                covered += 1
                if not pins_bash(effective_shell(step, job, doc)):
                    missing.append(f"{path}: {step.get('name')!r}")
    scanned = len(docs)
    if missing:
        fail(case, "every `run:` step that calls `set ... pipefail` inside "
                   "a job whose container image is caller-supplied must "
                   "declare `shell: bash` (directly, a job- or "
                   "workflow-level `defaults: run: shell:`, or a custom "
                   "shell command template whose program is bash) -- "
                   "without it, an adopter image resolving to a non-bash "
                   "default shell hits \"Illegal option -o pipefail\" "
                   "before the step writes its output. Missing on: "
                   + ", ".join(missing))
    elif covered == 0:
        fail(case, f"found zero pipefail-bearing steps in any "
                   f"caller-supplied-container job across {scanned} scanned "
                   f"workflow(s) -- if every such step were renamed or "
                   f"restructured this check may have silently stopped "
                   f"covering anything; an empty `missing` list alone does "
                   f"not prove the scan still matches real steps.")
    else:
        note(f"{covered} pipefail-bearing step(s) in caller-supplied-"
             f"container jobs across {scanned} scanned workflow(s) all "
             f"pin shell: bash")


def case_container_steps_pin_shell_bash():
    """Every `run:` step of a caller-supplied-container job resolves to a
    bash pin, pipefail or not (#795, #793). A step with no effective
    `shell:` takes the adopter image's own default shell, which need not
    be bash, so any bash-only construct a later edit adds would break only
    on that image. The pipefail case above is the subset whose failure was
    seen first; this is the whole class. The fleet meets it through each
    container-bound workflow's `defaults: run: shell: bash -e {0}` (the
    canonical comment is in pr-conversation.yml). That is what Actions uses
    on a host runner; inside a container an unpinned step otherwise runs
    as the image's `sh -e {0}` even when bash is installed, so the pin
    moved those steps from sh to bash. None of the 191 relied on behaviour
    sh and bash differ on (code review of #934).
    Shell precedence and the caller-supplied test come from wc_shell_pin,
    shared with the container-shell-safety skill. Composite-action steps
    are held to the same bar by case_composite_action_steps_pin_bash."""
    case = "every container-bound run: step pins bash"
    docs = _workflow_docs(case)
    covered = 0
    missing = []
    for path, doc in sorted(docs.items()):
        if doc is None:
            continue
        for job_name, job in (doc.get("jobs") or {}).items():
            job = job or {}
            if not is_container_bound(job):
                continue
            for step in job.get("steps") or []:
                step = step or {}
                if not step.get("run"):
                    continue
                covered += 1
                if not pins_bash(effective_shell(step, job, doc)):
                    missing.append(f"{path}: {job_name} / {step.get('name')!r}")
    if missing:
        fail(case, "every `run:` step in a job whose container image is "
                   "caller-supplied must resolve to a bash pin (its own "
                   "`shell:`, or a job- or workflow-level `defaults: run: "
                   "shell:` whose program is bash). Without one it runs "
                   "under the adopter image's default shell. Missing on: "
                   + ", ".join(missing))
    elif covered == 0:
        fail(case, f"found zero run: steps in any caller-supplied-container "
                   f"job across {len(docs)} scanned workflow(s); the scan "
                   f"has stopped matching real steps.")
    else:
        note(f"{covered} run: step(s) in caller-supplied-container jobs "
             f"across {len(docs)} scanned workflow(s) all pin bash")


def case_composite_action_steps_pin_bash():
    """Every `run:` step of a composite action pins bash through its own
    `shell:` (#795). The workflow-level `defaults: run: shell:` above never
    reaches a composite action: the runner reads `defaults` only outside an
    action's scope, and Actions requires `shell:` on every composite `run:`
    step. So the step's own keyword is the only pin there, and a `shell: sh`
    would run under the image's sh in a container job with nothing else to
    catch it. A custom template whose program is bash counts, as above."""
    case = "every composite-action run: step pins bash"
    covered = 0
    missing = []
    for dirpath, _dirs, names in sorted(os.walk(ACTIONS_DIR)):
        for name in sorted(names):
            if name not in ("action.yml", "action.yaml"):
                continue
            path = os.path.join(dirpath, name).replace(os.sep, "/")
            try:
                doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
            except yaml.YAMLError as exc:
                fail(case, f"{path}: could not parse as YAML ({exc}) -- "
                           f"cannot confirm its steps are covered, so this "
                           f"gate fails rather than silently dropping the "
                           f"file from coverage.")
                continue
            runs = doc.get("runs") or {}
            if runs.get("using") != "composite":
                continue
            for step in runs.get("steps") or []:
                step = step or {}
                if not step.get("run"):
                    continue
                covered += 1
                if not pins_bash(step.get("shell")):
                    missing.append(f"{path}: {step.get('name')!r}")
    if missing:
        fail(case, "every `run:` step of a composite action must set its "
                   "own `shell:` to bash (the keyword, or a command "
                   "template whose program is bash); workflow `defaults:` "
                   "do not apply inside a composite action, so a step "
                   "without one runs under the adopter image's default "
                   "shell. Missing on: " + ", ".join(missing))
    elif covered == 0:
        fail(case, f"found zero run: steps in any composite action under "
                   f"{ACTIONS_DIR}; the scan has stopped matching real "
                   f"steps.")
    else:
        note(f"{covered} composite-action run: step(s) all pin bash")


def case_container_jobs_use_in_job_paths():
    """No caller-supplied-container job, and no composite action, hands a
    container step a `${{ runner.temp }}`-style host path (watchdog run
    37264926550: "Write signals file" wrote to
    /home/runner/work/_temp/watchdog-signals.json, which does not exist
    inside the container). Inside a `container:` job those contexts
    (wc_shell_pin.HOST_PATH_CONTEXTS) evaluate to the host path; the
    runner maps it to the container mount only where it leads a whole
    one-line env value, which is what a step's `env:` and a JavaScript
    action's `with:` become. So the expression may appear only as that
    leading value; a `run:` body reads $RUNNER_TEMP / $GITHUB_WORKSPACE,
    and free text such as an agent prompt reads the wing-commander-context
    composite's `runner-temp` / `workspace` outputs. The full rule is the
    "Container-side paths" comment in that composite (-- see
    wing-commander-context/action.yml). Composite actions are held to the
    same rule, input defaults included, because any of them may run in a
    container job; they must read their inputs through `env:` (checked
    below), so a leading host-path input reaches them translated -- a
    `${{ inputs.x }}` in a composite `run:` body would receive it as the
    untranslated host path."""
    case = "container steps read in-job paths, not host-path expressions"
    docs = _workflow_docs(case)
    seen = 0
    bad = []
    for path, doc in sorted(docs.items()):
        if doc is None:
            continue
        jobs = doc.get("jobs") or {}
        if any(is_container_bound(j or {}) for j in jobs.values()):
            seen += len(host_path_exprs(doc.get("env") or {}))
            bad += [f"{path}: workflow {f}: {e}"
                    for f, e in env_host_path_misuses(doc.get("env"))]
        for job_name, job in jobs.items():
            job = job or {}
            if not is_container_bound(job):
                continue
            seen += len(host_path_exprs(job.get("env") or {}))
            bad += [f"{path}: {job_name} {f}: {e}"
                    for f, e in env_host_path_misuses(job.get("env"))]
            for step in job.get("steps") or []:
                step = step or {}
                seen += len(host_path_exprs(
                    [step.get(k) for k in ("run", "env", "with",
                                           "working-directory")]))
                bad += [f"{path}: {job_name} / {step.get('name')!r} {f}: {e}"
                        for f, e in host_path_misuses(step)]
    for dirpath, _dirs, names in sorted(os.walk(ACTIONS_DIR)):
        for name in sorted(names):
            if name not in ("action.yml", "action.yaml"):
                continue
            path = os.path.join(dirpath, name).replace(os.sep, "/")
            try:
                doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
            except yaml.YAMLError:
                continue  # reported by case_composite_action_steps_pin_bash
            defaults = {k: (v or {}).get("default")
                        for k, v in (doc.get("inputs") or {}).items()
                        if (v or {}).get("default") is not None}
            seen += len(host_path_exprs(defaults))
            bad += [f"{path}: input default {f[4:]}: {e}"
                    for f, e in env_host_path_misuses(defaults)]
            for step in (doc.get("runs") or {}).get("steps") or []:
                step = step or {}
                seen += len(host_path_exprs(
                    [step.get(k) for k in ("run", "env", "with",
                                           "working-directory")]))
                bad += [f"{path}: {step.get('name')!r} {f}: {e}"
                        for f, e in host_path_misuses(step)]
                bad += [f"{path}: {step.get('name')!r} run: {e} (read the "
                        f"input through env:)"
                        for e in composite_run_input_exprs(step)]
    if bad:
        fail(case, "a host-path context expression reaches a container "
                   "step untranslated (the container sees the host path, "
                   "which it does not mount). In a run: body read "
                   "$RUNNER_TEMP / $GITHUB_WORKSPACE; in free text read "
                   "steps.ctx.outputs.runner-temp / .workspace from "
                   "wing-commander-context; as an env:/with: value keep "
                   "the expression as the whole value's leading part, on "
                   "one line. Found: " + "; ".join(bad))
    elif seen == 0:
        fail(case, "found zero host-path context expressions in any "
                   "caller-supplied-container job or composite action; the "
                   "scan has stopped matching real steps.")
    else:
        note(f"{seen} host-path context expression(s) in container jobs "
             f"and composite actions all reach their steps translated")


def case_in_job_path_detector_detects():
    """The detector behind case_container_jobs_use_in_job_paths flags each
    untranslated shape and passes each translated one, so a green verdict
    above means the scan works, not that the helper went blind."""
    case = "in-job path detector detects"
    flagged = {
        "run body": {"run": 'printf x > "${{ runner.temp }}/f"'},
        "format() in run": {"run": "cat ${{ format('{0}/f', runner.temp) }}"},
        "workspace in run": {"run": "cd ${{ github.workspace }}"},
        "mid-prompt": {"with": {"prompt": "Read ${{ runner.temp }}/f"}},
        "second line": {"with": {"path": "${{ runner.temp }}/a\n"
                                          "${{ runner.temp }}/b"}},
        "two paths": {"env": {"X": "${{ runner.temp }}/a ${{ runner.temp }}/b"}},
        "mid env": {"env": {"X": "--out=${{ runner.temp }}/f"}},
    }
    passed = {
        "leading with": {"with": {"path": "${{ runner.temp }}/f"}},
        "leading env": {"env": {"X": "${{ github.workspace }}/e"}},
        "bare env": {"env": {"X": "${{ runner.temp }}"}},
        "in-job run": {"run": 'printf x > "$RUNNER_TEMP/f"'},
        "ctx output": {"with": {"prompt": "Read ${{ steps.ctx.outputs.runner-temp }}/f"}},
    }
    wrong = [k for k, st in flagged.items() if not host_path_misuses(st)]
    wrong += [k for k, st in passed.items() if host_path_misuses(st)]
    if env_host_path_misuses({"X": "a ${{ runner.temp }}"}) == []:
        wrong.append("job env mid-value")
    if not composite_run_input_exprs({"run": 'cat "${{ inputs.body-file }}"'}):
        wrong.append("composite run: reads an input")
    if composite_run_input_exprs({"env": {"F": "${{ inputs.body-file }}"},
                                  "run": 'cat "$F" "${{ github.event.inputs.x }}"'}):
        wrong.append("composite env: input read")
    if wrong:
        fail(case, "wc_shell_pin's in-job path detectors misclassify: "
                   + ", ".join(wrong))


CASES = [
    case_healthy_transcript_emits_a_valid_record,
    case_missing_transcript_degrades,
    case_empty_transcript_degrades,
    case_unparseable_transcript_degrades,
    case_repeated_invocation_in_one_job_gets_distinct_record_keys,
    case_branch_advance_composite_matches_pre_refactor_inline_bash,
    case_branch_advance_availability_follows_contract_or_rule,
    case_plan_tasks_branch_advance_call_sites_emit_conforming_records,
    case_spec_identity_is_own_recorded_verbatim,
    case_multi_model_record_tokens_sum_across_per_model,
    case_refusal_flag_follows_terminal_stop_reason,
    case_permission_denials_counted_by_tool_class,
    case_permission_denials_empty_list_is_zero,
    case_permission_denials_missing_list_is_unavailable,
    case_board_loop_writer_records_are_uploaded,
    case_uploaded_agent_records_read_only_their_own_transcript,
    case_moved_step_bodies_are_scanned,
    case_cost_line_formatter_has_exactly_one_home,
    case_cost_report_has_exactly_one_home,
    case_container_pipefail_steps_pin_shell_bash,
    case_container_steps_pin_shell_bash,
    case_composite_action_steps_pin_bash,
    case_container_jobs_use_in_job_paths,
    case_in_job_path_detector_detects,
]


def run_suite():
    global failures
    failures = []
    for case in CASES:
        case()
    return list(failures)


# --- mutation check ---------------------------------------------------------
# Proves the suite can fail for the reason it exists: if step_index ever
# stopped being part of record_key, this file's whole point (T061 — "neither
# record overwriting the other") would be silently lost.
MUTATION_LABEL = "record_key drops step_index (records collide across a job's repeated invocations)"


def mutate(script):
    return script.replace(
        'RECORD_KEY="${RUN_ID}:${JOB_KEY}:${STEP_INDEX}"',
        'RECORD_KEY="${RUN_ID}:${JOB_KEY}"')


def main():
    global BASH
    use_utf8_stdout()
    ensure_jq()
    BASH = resolve_bash()

    real = run_suite()
    if real:
        print(f"{len(real)} failure(s) against the shipped action.")
        return 1

    global SCRIPT, MUTATING
    original = SCRIPT
    mutated = mutate(original)
    if mutated == original:
        print(f"::error file={ACTION}::this gate's mutation no longer "
              f"changes the script — the code it keys on has been "
              f"rewritten. Re-point it at the current implementation.")
        return 1

    MUTATING = True
    SCRIPT = mutated
    caught = run_suite()
    SCRIPT = original
    MUTATING = False
    mutation_failed = False
    if not caught:
        print(f"::error file={ACTION}::mutation {MUTATION_LABEL!r} was NOT "
              f"caught — the suite passed against a knowingly broken "
              f"script, so its green verdict on the real one means nothing.")
        mutation_failed = True
    else:
        print(f"note: mutation caught ({MUTATION_LABEL}): {len(caught)} "
              f"case(s) failed as intended")

    residual = run_suite()
    if residual:
        print(f"::error::gate left the script mutated; {len(residual)} "
              f"failure(s) on the re-run.")
        mutation_failed = True

    print(f"verify-metrics-summary-record-emission: {len(CASES)} case(s) "
          f"checked; {'mutation caught' if not mutation_failed else 'FAILED'}.")
    return 1 if mutation_failed else 0


if __name__ == "__main__":
    sys.exit(main())

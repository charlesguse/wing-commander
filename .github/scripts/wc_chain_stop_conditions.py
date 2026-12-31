#!/usr/bin/env python3
"""Shared plumbing for the chain-stop notice's survivor-job conditions.

WHY THIS EXISTS
----------------
Gate 29 (`verify-chain-stop-notice.py`) and the refusal-exclusion check
(`verify-chain-stop-refusal-exclusion.py`, User Story 3) both need to
extract and evaluate the same seven survivor-job `if:` conditions
(specs/041-implement-stall-notice). A Python module cannot `import` a
hyphenated filename, so this lives under the `wc_` prefix — shared module,
exempt from the gate-wiring rule (`wc_gate_registry.py`), imported by both.

The evaluator is wc_gha_expr, the one evaluator (code review of #940:
research.md D8's Python-`eval` transpiler compared case-sensitively where
GitHub does not). `needs.<job>.result` / `needs.<job>.outputs.<name>` /
`inputs.<name>` are read from a modelled context and `cancelled()` from
the caller; any other reference or status function is a ValueError.
"""
import copy
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_gha_expr import evaluate_if as gha_evaluate_if  # noqa: E402
from wc_shell_harness import find_job  # noqa: E402

def evaluate(expr, needs, inputs, cancelled):
    """True/False for GHA expression `expr` under the given modelled context."""
    ctx = {"cancelled()": cancelled}
    for job, data in (needs or {}).items():
        ctx[f"needs.{job}.result"] = (data or {}).get("result", "")
        for name, value in ((data or {}).get("outputs") or {}).items():
            ctx[f"needs.{job}.outputs.{name}"] = value
    for name, value in (inputs or {}).items():
        ctx[f"inputs.{name}"] = value
    try:
        return gha_evaluate_if(expr, ctx, known=("needs.", "inputs."))
    except ValueError as exc:
        raise ValueError(f"could not evaluate {expr!r}: {exc}") from exc


def _split_top_level(expr, op):
    """Split `expr` on `op` ('&&' or '||') at paren depth 0 only. A
    '...' string literal (`''` is an escaped quote) is skipped whole, so
    a `)` or an operator inside one neither moves the depth nor splits."""
    parts, depth, start, i = [], 0, 0, 0
    while i < len(expr):
        ch = expr[i]
        if ch == "'":
            i += 1
            while i < len(expr):
                if expr[i] == "'":
                    if expr.startswith("''", i):
                        i += 2
                        continue
                    break
                i += 1
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif depth == 0 and expr.startswith(op, i):
            parts.append(expr[start:i])
            i += len(op)
            start = i
            continue
        i += 1
    parts.append(expr[start:])
    return [p.strip() for p in parts]


def _strip_outer_parens(term):
    """`(x)` -> `x`, repeatedly, while the opening paren at index 0 is
    the one that closes at the last character (quote-aware, as above)."""
    while term.startswith("(") and term.endswith(")"):
        depth, i, closes_at = 0, 0, None
        while i < len(term):
            ch = term[i]
            if ch == "'":
                i += 1
                while i < len(term) and not (
                        term[i] == "'" and not term.startswith("''", i)):
                    i += 2 if term.startswith("''", i) else 1
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    closes_at = i
                    break
            i += 1
        if closes_at != len(term) - 1:
            break
        term = term[1:-1].strip()
    return term


_NOT_FAILURE_RE = re.compile(
    r"^needs\.([A-Za-z0-9_-]+)\.result\s*!=\s*'failure'$")


def dead_failure_arms(expr):
    """Jobs whose `== 'failure'` arm sits under a same-job `!= 'failure'`
    top-level conjunct, i.e. an arm the guard makes unreachable (#728).

    Only a condition that is one top-level `&&` chain is analysed (a
    top-level `||` means no conjunct is guaranteed to hold). Returns the
    sorted job ids with such a dead arm; empty when none.
    """
    if len(_split_top_level(expr, "||")) > 1:
        return []
    conjuncts = _split_top_level(expr, "&&")
    guarded = {m.group(1) for c in conjuncts
               for m in [_NOT_FAILURE_RE.match(_strip_outer_parens(c))] if m}
    dead = set()
    for job in guarded:
        arm = re.compile(
            rf"needs\.{re.escape(job)}\.result\s*==\s*'failure'")
        if any(arm.search(c) for c in conjuncts):
            dead.add(job)
    return sorted(dead)


# --------------------------------------------------------------- call sites

CALL_SITES = [
    {"file": ".github/workflows/implement.yml", "job_id": "stalled",
     "entry": "implement-pre", "upstream": ["verify-image-prerequisites"],
     # The later job that consolidates the cycle and its retry (spec 145):
     # it reports final-ok, and its own death must be announced too.
     "finish": "implement-finish",
     # The entry job says whether a cycle is due; the agent and publish jobs
     # run after it and hold no notice step of their own (spec 145).
     "agent": "implement", "publish": "implement-publish",
     "exhausted_retry": True, "mode": None},
    {"file": ".github/workflows/clarify.yml", "job_id": "stalled",
     "entry": "clarify", "upstream": ["verify-image-prerequisites"],
     "exhausted_retry": False, "mode": None},
    {"file": ".github/workflows/finalize.yml", "job_id": "stalled",
     "entry": "finalize", "upstream": ["verify-image-prerequisites"],
     "exhausted_retry": False, "mode": None},
    {"file": ".github/workflows/intake.yml", "job_id": "stalled",
     "entry": "intake", "upstream": ["verify-image-prerequisites"],
     "exhausted_retry": False, "mode": None},
    {"file": ".github/workflows/pr-conversation.yml", "job_id": "stalled",
     "entry": "classify-and-announce", "upstream": ["verify-image-prerequisites"],
     "exhausted_retry": False, "mode": None},
    {"file": ".github/workflows/tasks.yml", "job_id": "stalled",
     "entry": "tasks", "upstream": ["verify-image-prerequisites", "resolve-spec"],
     "exhausted_retry": False, "mode": ("mode", "generate")},
    {"file": ".github/workflows/tasks.yml", "job_id": "stalled-approved",
     "entry": "tasks-approved", "upstream": ["verify-image-prerequisites", "resolve-spec"],
     "exhausted_retry": False, "mode": ("mode", "approved")},
]


def extract_condition(site):
    job = find_job(site["file"], site["job_id"])
    cond = job.get("if")
    if not cond or not isinstance(cond, str):
        sys.exit(f"::error file={site['file']}::job {site['job_id']!r} has no "
                 f"string `if:` — nothing to evaluate.")
    return cond


def default_needs(site):
    """All declared jobs succeeding with no outputs — a healthy run."""
    needs = {j: {"result": "success", "outputs": {}} for j in site["upstream"]}
    needs[site["entry"]] = {"result": "success", "outputs": {}}
    return needs


def inputs_for(site):
    return dict([site["mode"]]) if site["mode"] else {}


def fixtures_for(site):
    """(label, needs, cancelled, expect) rows — contracts/chain-stop-gate-
    coverage.md's fixture table, per call site."""
    entry = site["entry"]
    upstream = site["upstream"][0]
    rows = []

    def row(label, overrides, expect, cancelled=False):
        needs = copy.deepcopy(default_needs(site))
        for job, patch in overrides.items():
            needs.setdefault(job, {"result": "success", "outputs": {}})
            needs[job].update({k: v for k, v in patch.items() if k != "outputs"})
            needs[job].setdefault("outputs", {})
            needs[job]["outputs"].update(patch.get("outputs", {}))
        rows.append((label, needs, cancelled, expect))

    row("healthy run", {}, False)
    row("entry job success, refusal-reason set", {
        entry: {"outputs": {"refusal-reason": "missing credential"}}}, False)
    row("entry job failure, refusal-reason set", {
        entry: {"result": "failure", "outputs": {"refusal-reason": "missing credential"}}},
        False)
    row("entry job failure, refusal-reason empty", {
        entry: {"result": "failure"}}, True)
    row("entry job skipped", {entry: {"result": "skipped"}}, True)
    row("upstream dependency failure, entry job skipped", {
        upstream: {"result": "failure"}, entry: {"result": "skipped"}}, False)
    row("run cancelled", {entry: {"result": "failure"}}, False, cancelled=True)
    if site["exhausted_retry"]:
        finish = site["finish"]
        row("exhausted retry: entry success, final-ok false, no refusal", {
            finish: {"outputs": {"final-ok": "false"}}}, True)
        row("consolidating job failure, no final-ok", {
            finish: {"result": "failure"}}, True)
        row("consolidating job cancelled while the run was not", {
            finish: {"result": "cancelled"}}, True)
        row("consolidating job skipped (a skipped cycle)", {
            finish: {"result": "skipped"}}, False)
        agent, publish = site["agent"], site["publish"]
        due = {"outputs": {"proceed": "true"}}
        for job, what in ((agent, "agent"), (publish, "publish")):
            for result in ("failure", "cancelled"):
                row(f"{what} job {result} while the run was not", {
                    entry: due, job: {"result": result}}, True)
        row("a due cycle whose agent job was skipped", {
            entry: due, agent: {"result": "skipped"}}, True)
        row("no cycle due: the later jobs are skipped", {
            entry: {"outputs": {"proceed": "false"}},
            agent: {"result": "skipped"}, publish: {"result": "skipped"},
            finish: {"result": "skipped"}}, False)
        row("the agent job published nothing: the publish job is skipped", {
            entry: due, agent: {"result": "success"},
            publish: {"result": "skipped"}, finish: {"result": "skipped"}}, False)
    if len(site["upstream"]) > 1:
        extra = site["upstream"][1]
        row(f"{extra} refused, entry job also failed/skipped", {
            extra: {"outputs": {"refusal-reason": "cannot resolve a spec slug"}},
            entry: {"result": "skipped"}}, False)
    return rows


def run_suite(site, cond):
    inputs = inputs_for(site)
    failures = []
    for label, needs, cancelled, expect in fixtures_for(site):
        try:
            actual = evaluate(cond, needs, inputs, cancelled)
        except ValueError as exc:
            failures.append(f"{site['file']}:{site['job_id']} [{label}]: {exc}")
            continue
        if actual != expect:
            failures.append(
                f"{site['file']}:{site['job_id']} [{label}]: expected "
                f"{expect}, got {actual} — needs={needs} cancelled={cancelled}")
    return failures

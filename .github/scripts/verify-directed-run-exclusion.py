#!/usr/bin/env python3
"""Gate 201 — a directed board-loop run honours board exclusion
(specs/148-directed-run-exclusion, FR-001..FR-008, SC-001..SC-005).

WHY THIS EXISTS
---------------
A directed triage/review/readiness run used to act on whatever issue it was
aimed at, including an excluded one (`auto-release:failed`, `board:stalled`,
a settled disposition, a lifecycle label), and the prove step could then
record the stand-down as a passed proof. The rule now has one home,
board_eligibility.directed_admission(); this gate holds:

1. the rule's results for every exclusion reason, the duplicate re-admission
   carve-out and unreadable input (fixtures below);
2. board-loop.yml's shape: a `directed-admission` job that only calls the
   rule, every `checked` stage gated on its output, no override input, and
   the prove step's `excluded` metrics label matching board_prove's;
3. the per-stage table: DIRECTED_EXCLUSION's keys equal
   board_prove.aimable_jobs, a `checked` stage has a gate, an `exempt` stage
   has a reason.

`--self-test` runs each structural failure branch against a mutated copy.
"""
import copy
import json
import os
import re
import sys

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from board_eligibility import DIRECTED_EXCLUSION, directed_admission  # noqa: E402
from board_prove import aimable_jobs, directed_run_effect  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BOARD_LOOP = os.path.join(REPO_ROOT, ".github", "workflows", "board-loop.yml")

BOT = "wing-commander[bot]"
GATE_REF = "needs.directed-admission.outputs.admitted"
GATE_CLAUSE = GATE_REF + " == 'true'"
# The one shape every gated job carries, as a top-level `&&` conjunct of
# its `if:` (round-3 review of #1530): a checked directed stage runs only on
# an admitted target; any other run (ordinary, or a directed `prove`) skips
# the clause. `{stages}` is the JSON list of DIRECTED_EXCLUSION's checked
# stages, in table order.
GATE_CONJUNCT = ("(!contains(fromJSON('{stages}'), inputs.directed-stage) || "
                 "(needs.directed-admission.result == 'success' && " + GATE_CLAUSE + "))")
OVERRIDE_INPUT_RE = re.compile(r"override|force|bypass|ignore|skip-exclu", re.IGNORECASE)


def _issue(state="OPEN", labels=(), number=7, **extra):
    issue = {"number": number, "state": state, "labels": [{"name": n} for n in labels]}
    issue.update(extra)
    return issue


def _dup_comment(spec_request):
    body = ('done\n<!-- wing-commander-board-item: {"step": "duplicate", '
            '"spec_request": %d} -->' % spec_request)
    return {"created_at": "2026-12-01T00:00:00Z", "body": body,
            "user": {"login": BOT, "type": "Bot"}}


# (name, issue, comments, spec-request states, admitted, reason, unreadable)
ADMISSION_CASES = [
    ("open plain issue", _issue(labels=["pipeline-defect"]), [], {}, True, None, False),
    ("closed", _issue(state="CLOSED"), [], {}, False, "closed", False),
    ("board:stalled", _issue(labels=["board:stalled"]), [], {}, False, "board:stalled", False),
    ("settled disposition", _issue(labels=["disposition:tracking"]), [], {}, False,
     "disposition:tracking", False),
    ("lifecycle stage label", _issue(labels=["stage:implement"]), [], {}, False,
     "stage:implement", False),
    ("lifecycle spec label", _issue(labels=["spec:148"]), [], {}, False, "spec:148", False),
    ("spec-request label", _issue(labels=["spec-request"]), [], {}, False, "spec-request", False),
    ("spec-proposal label", _issue(labels=["spec-proposal"]), [], {}, False, "spec-proposal", False),
    ("auto-release:failed", _issue(labels=["auto-release:failed"]), [], {}, False,
     "auto-release:failed", False),
    ("auto-update:tracking", _issue(labels=["auto-update:tracking"]), [], {}, False,
     "auto-update:tracking", False),
    ("duplicate, spec-request closed",
     _issue(labels=["disposition:duplicate"]), [_dup_comment(5)], {5: "CLOSED"}, True, None, False),
    ("duplicate, spec-request open",
     _issue(labels=["disposition:duplicate"]), [_dup_comment(5)], {5: "OPEN"}, False,
     "disposition:duplicate", False),
    ("duplicate plus another exclusion",
     _issue(labels=["disposition:duplicate", "board:stalled"]), [_dup_comment(5)], {5: "CLOSED"},
     False, "board:stalled", False),
    ("no issue", None, [], {}, False, "unreadable", True),
    ("non-numeric number", _issue(number="abc"), [], {}, False, "unreadable", True),
    ("a pull request", _issue(pull_request={"url": "x"}), [], {}, False, "unreadable", True),
    ("labels unreadable", {"number": 7, "state": "OPEN"}, [], {}, False, "unreadable", True),
]


def check_admission_cases():
    problems = []
    for name, issue, comments, states, admitted, reason, unreadable in ADMISSION_CASES:
        got = directed_admission(issue, comments, BOT, states)
        want = {"admitted": admitted, "reason": reason, "unreadable": unreadable}
        if got != want:
            problems.append("directed_admission {0}: expected {1}, got {2}".format(name, want, got))
        else:
            print("[ok] directed_admission {0}".format(name))
    return problems


def check_table(table, aimable):
    problems = []
    missing = sorted(set(aimable) - set(table))
    extra = sorted(set(table) - set(aimable))
    for stage in missing:
        problems.append("aimable stage '{0}' has no DIRECTED_EXCLUSION row -- decide "
                        "checked or exempt".format(stage))
    for stage in extra:
        problems.append("DIRECTED_EXCLUSION names '{0}', which is not an aimable stage".format(stage))
    for stage, row in sorted(table.items()):
        mode = (row or {}).get("mode")
        if mode not in ("checked", "exempt"):
            problems.append("DIRECTED_EXCLUSION['{0}'] mode must be checked or exempt".format(stage))
        elif mode == "exempt" and not (row.get("reason") or "").strip():
            problems.append("DIRECTED_EXCLUSION['{0}'] is exempt with no reason".format(stage))
    return problems


def _top_level_split(expr, op):
    """`expr` split on `op` (`&&` or `||`) outside parentheses and quotes."""
    parts, depth, quoted, start, i = [], 0, False, 0, 0
    while i < len(expr):
        ch = expr[i]
        if ch == "'":
            quoted = not quoted
        elif not quoted and ch == "(":
            depth += 1
        elif not quoted and ch == ")":
            depth -= 1
        elif not quoted and depth == 0 and expr.startswith(op, i):
            parts.append(expr[start:i].strip())
            i += len(op)
            start = i
            continue
        i += 1
    parts.append(expr[start:].strip())
    return parts


def _gated(cond, checked):
    """True when `cond` (a job's `if:`) carries GATE_CONJUNCT for `checked`
    as a top-level `&&` conjunct and has no top-level `||` that could bypass
    it."""
    expr = " ".join(str(cond or "").split())
    if expr.startswith("${{") and expr.endswith("}}"):
        expr = expr[3:-2].strip()
    if len(_top_level_split(expr, "||")) != 1:
        return False
    want = GATE_CONJUNCT.format(stages=json.dumps(checked, separators=(",", ":")))
    return want in _top_level_split(expr, "&&")


def _triggers(doc):
    return doc.get("on") if "on" in doc else doc.get(True)


def check_workflow(doc, table):
    problems = []
    jobs = doc.get("jobs") or {}
    adm = jobs.get("directed-admission")
    if not adm:
        return ["board-loop.yml has no directed-admission job"]

    inputs = ((_triggers(doc) or {}).get("workflow_dispatch") or {}).get("inputs") or {}
    for name in inputs:
        if OVERRIDE_INPUT_RE.search(name):
            problems.append("workflow_dispatch input '{0}' reads as an exclusion override".format(name))

    runs = "\n".join(step.get("run", "") for step in adm.get("steps") or [])
    if "board_eligibility.py directed-admission" not in runs:
        problems.append("directed-admission does not call board_eligibility.py directed-admission")
    # Structural: the only value that reaches the `admitted` output is the
    # rule's own `.admitted` field, so no other logic can decide admission.
    out_writes = [ln.strip() for ln in runs.splitlines() if "GITHUB_OUTPUT" in ln]
    assigns = [ln.strip() for ln in runs.splitlines() if re.match(r"\s*admitted=", ln)]
    if out_writes != ['echo "admitted=$admitted" >> "$GITHUB_OUTPUT"'] or len(assigns) != 1 \
            or "jq -r '.admitted'" not in assigns[0] or '"$result"' not in assigns[0]:
        problems.append("directed-admission inlines the exclusion rule: `admitted` must be "
                        "written only from directed_admission()'s own result")
    uploads = [s for s in adm.get("steps") or []
               if str(s.get("uses", "")).startswith("actions/upload-artifact@")
               and (s.get("with") or {}).get("name") == "directed-stand-down"]
    if not uploads:
        problems.append("directed-admission never uploads the directed-stand-down artifact")
    # Round-3 review of #1530: an unreadable target is recorded by the admit
    # step itself (reason `unreadable`, then exit 1) and uploaded by a
    # !cancelled() step, so prove tells it from any other job failure
    # (checkout, token), which leaves no record and stays recoverable.
    upload_if = " ".join(str((uploads or [{}])[0].get("if") or "").split())
    if uploads and not ("!cancelled()" in upload_if
                        and "steps.admit.outcome == 'failure'" in upload_if
                        and "steps.admit.outputs.admitted == 'false'" in upload_if):
        problems.append("the directed-stand-down upload does not run on the admit step's "
                        "unreadable path (!cancelled() and steps.admit.outcome == 'failure')")
    if ("jq -n '{reason: \"unreadable\"}' > \"$RUNNER_TEMP/directed-stand-down.json\""
            not in runs):
        problems.append("the admit step's unreadable path writes no `unreadable` stand-down record")
    # Round-3 review of #1530: a transient API error on either read must not
    # read as an unreadable (non-recoverable `excluded`) target.
    for reader in ("read_issue", "read_comments"):
        if "read_with_retry {0}".format(reader) not in runs:
            problems.append("directed-admission reads the issue without retry ({0})".format(reader))
    if "inputs.override" in str(adm) or any(OVERRIDE_INPUT_RE.search(k) for k in
                                            re.findall(r"inputs\.([\w-]+)", str(adm))):
        problems.append("directed-admission reads an override-shaped input")

    checked = [stage for stage, row in table.items() if (row or {}).get("mode") == "checked"]
    for stage in sorted(checked):
        job = jobs.get(stage)
        if not job:
            problems.append("checked stage '{0}' has no job in board-loop.yml".format(stage))
            continue
        needs = job.get("needs") or []
        needs = [needs] if isinstance(needs, str) else needs
        if "directed-admission" not in needs or not _gated(job.get("if"), checked):
            problems.append("checked stage '{0}' is not gated on {1} (a top-level `&&` "
                            "conjunct of the shape {2})".format(
                                stage, GATE_REF, GATE_CONJUNCT.format(stages=json.dumps(checked))))

    rm = jobs.get("resolve-model") or {}
    if not _gated(rm.get("if"), checked):
        problems.append("resolve-model is not gated on {0}".format(GATE_REF))

    prove_text = str(jobs.get("prove"))
    effect = directed_run_effect("auto-release:failed")
    if effect["metrics_label"] not in prove_text:
        problems.append("prove does not carry the metrics label '{0}'".format(effect["metrics_label"]))
    return problems


def load_workflow():
    with open(BOARD_LOOP, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def self_test():
    doc = load_workflow()
    failures = 0

    def expect(name, problems, needle):
        nonlocal failures
        if any(needle in p for p in problems):
            print("[ok] self-test {0}".format(name))
        else:
            failures += 1
            print("::error::verify-directed-run-exclusion self-test {0}: expected a problem "
                  "containing {1!r}, got {2}".format(name, needle, problems))

    if check_workflow(doc, DIRECTED_EXCLUSION):
        failures += 1
        print("::error::verify-directed-run-exclusion self-test: the unmutated workflow is not clean")

    def admit_step(d):
        return next(s for s in d["jobs"]["directed-admission"]["steps"] if s.get("id") == "admit")

    mutated = copy.deepcopy(doc)
    admit_step(mutated)["run"] += "\nadmitted=true\n"
    expect("an inlined rule", check_workflow(mutated, DIRECTED_EXCLUSION), "inlines the exclusion rule")

    mutated = copy.deepcopy(doc)
    mutated["jobs"]["triage"]["if"] = str(mutated["jobs"]["triage"]["if"]).replace(GATE_REF, "true")
    expect("an ungated checked stage", check_workflow(mutated, DIRECTED_EXCLUSION), "not gated on")

    # The clause must be a top-level && conjunct (round-3 review of #1530):
    # an || bypass, a negation, or the pre-fix `directed-stage == ''` shape
    # that skips the stage on any other directed value all fail.
    for label, job, rewrite in (
            ("an || bypass", "review",
             lambda c: c.strip() + " || inputs.directed-stage == 'review'"),
            ("a negated clause", "readiness",
             lambda c: c.replace("(!contains(fromJSON", "!(!contains(fromJSON", 1)),
            ("an empty-stage-only clause", "review",
             lambda c: c.replace("!contains(fromJSON('[\"triage\",\"review\",\"readiness\"]'), "
                                 "inputs.directed-stage)", "inputs.directed-stage == ''", 1)),
            ("a stage-list drift", "triage",
             lambda c: c.replace('"triage","review","readiness"', '"triage","review"', 1))):
        mutated = copy.deepcopy(doc)
        before = str(mutated["jobs"][job]["if"])
        mutated["jobs"][job]["if"] = rewrite(before)
        if mutated["jobs"][job]["if"] == before:
            failures += 1
            print("::error::verify-directed-run-exclusion self-test {0}: the mutation changed "
                  "nothing".format(label))
            continue
        expect(label, check_workflow(mutated, DIRECTED_EXCLUSION), "not gated on")

    mutated = copy.deepcopy(doc)
    mutated["jobs"]["resolve-model"]["if"] = "true"
    expect("an ungated resolve-model", check_workflow(mutated, DIRECTED_EXCLUSION),
           "resolve-model is not gated")

    mutated = copy.deepcopy(doc)
    trig = _triggers(mutated)
    trig["workflow_dispatch"]["inputs"]["override-exclusion"] = {"required": False}
    expect("an override input", check_workflow(mutated, DIRECTED_EXCLUSION), "override")

    mutated = copy.deepcopy(doc)
    upload = next(s for s in mutated["jobs"]["directed-admission"]["steps"]
                  if (s.get("with") or {}).get("name") == "directed-stand-down")
    upload["if"] = "steps.admit.outputs.admitted == 'false'"
    expect("an upload that misses the unreadable path",
           check_workflow(mutated, DIRECTED_EXCLUSION), "unreadable path")

    mutated = copy.deepcopy(doc)
    admit_step(mutated)["run"] = admit_step(mutated)["run"].replace('{reason: "unreadable"}', "{}")
    expect("an unreadable path with no record", check_workflow(mutated, DIRECTED_EXCLUSION),
           "writes no `unreadable` stand-down record")

    mutated = copy.deepcopy(doc)
    admit_step(mutated)["run"] = admit_step(mutated)["run"].replace(
        "read_with_retry read_issue", "read_issue")
    expect("an issue read without retry", check_workflow(mutated, DIRECTED_EXCLUSION),
           "without retry (read_issue)")

    mutated = copy.deepcopy(doc)
    del mutated["jobs"]["directed-admission"]
    expect("a missing job", check_workflow(mutated, DIRECTED_EXCLUSION), "no directed-admission job")

    table = {k: v for k, v in DIRECTED_EXCLUSION.items() if k != "readiness"}
    expect("a missing table row", check_table(table, aimable_jobs), "readiness")
    table = dict(DIRECTED_EXCLUSION, extra={"mode": "checked"})
    expect("an extra table row", check_table(table, aimable_jobs), "'extra'")
    table = dict(DIRECTED_EXCLUSION, prove={"mode": "exempt"})
    expect("an exempt stage without a reason", check_table(table, aimable_jobs), "no reason")
    mutated = copy.deepcopy(DIRECTED_EXCLUSION)
    mutated["prove"] = {"mode": "checked"}
    expect("a checked stage without a gate",
           check_workflow(doc, mutated), "not gated on")

    print("verify-directed-run-exclusion self-test: {0} failure(s).".format(failures))
    return 1 if failures else 0


def run():
    problems = check_admission_cases()
    problems += check_table(DIRECTED_EXCLUSION, aimable_jobs)
    problems += check_workflow(load_workflow(), DIRECTED_EXCLUSION)
    for problem in problems:
        print("::error::verify-directed-run-exclusion: {0}".format(problem))
    print("verify-directed-run-exclusion: {0} failure(s).".format(len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv[1:] else run())

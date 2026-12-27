#!/usr/bin/env python3
"""Gate 207 -- the lifecycle review gate has one memory: the shared
reviewer's (specs/151-gate-shared-reviewer-memory, FR-009, SC-005).

lifecycle-review-gate.yml once computed its own finding identity (a
title-and-file fingerprint, wc_review_finding_fingerprint), wrote its own
round records (wc_convergence round markers on the PR's reviews), kept its
own `folded_fingerprints`/`filed_fingerprints` ledger, ran its own reviewer
agent and fed the not-converging rules from those records. Every one of
those is a second memory beside the shared reviewer's, and a reworded
finding read as new by one of them is the defect spec 151 removes. This
gate fails when any of them comes back, in the workflow or in the helper it
runs (wc_lifecycle_final_round.py), and when the gate stops reading the
shared reviewer's confirmed records:

  1. the workflow names none of the old identity, record or ledger forms
     and runs no agent of its own;
  2. the workflow dispatches wing-commander-shared-pr-reviewer.yml through
     wing-commander-dispatch-and-wait and reads its round with
     wc_lifecycle_final_round.py;
  3. the helper reads only confirmed shared records
     (wc_shared_review.confirmed_from_github), feeds the not-converging
     rules from them (wc_convergence.evaluate_shared) and imports none of
     the old forms;
  4. run, the helper keys a fold by the shared id: a reworded finding with
     the same id is the same, still pending, fold.

Run: python3 .github/scripts/verify-lifecycle-gate-single-memory.py [--self-test]
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
WORKFLOW = os.path.join(ROOT, ".github", "workflows", "lifecycle-review-gate.yml")
HELPER = os.path.join(HERE, "wc_lifecycle_final_round.py")

# (pattern, what it is): each is a second memory beside the shared one.
FORBIDDEN_IN_WORKFLOW = (
    (r"wc_review_finding_fingerprint", "the gate's own title-and-file fingerprint identity"),
    (r"\bfingerprint\(", "a finding fingerprint computed by the gate"),
    (r"folded[_-]fingerprints", "the gate's own folded-findings ledger"),
    (r"filed[_-]fingerprints", "the gate's own filed-findings ledger"),
    (r"\bround_record_marker\b|\bvoid_round_record_marker\b", "a gate-own round record"),
    (r"\bread_round_records\b", "the gate's own round records read as memory"),
    (r"\bround_findings\b", "the gate's own round-record entries"),
    (r"wc_convergence\.py\s+(evaluate|rearmed|record)\b",
     "convergence fed from the gate's own round records"),
    (r"from\s+wc_convergence\s+import[^\n]*\bevaluate\b(?!_shared)",
     "convergence fed from the gate's own round records"),
    (r"anthropics/claude-code-action", "a reviewer agent of the gate's own"),
)
FORBIDDEN_IN_HELPER = (
    (r"wc_review_finding_fingerprint", "the old title-and-file fingerprint identity"),
    (r"\bround_record_marker\b|\bvoid_round_record_marker\b", "a gate-own round record"),
    (r"\bread_round_records\b", "the old gate's round records read as memory"),
    (r"\bround_findings\b", "the old gate's round-record entries"),
    (r"\bevaluate\((?!_shared)", "convergence fed from records other than the shared ones"),
    (r"\bimport\s+evaluate\b|,\s*evaluate\b(?!_shared)", "convergence fed from records other than the shared ones"),
)
REQUIRED_IN_WORKFLOW = (
    (r"wing-commander-dispatch-and-wait", "the shared round is dispatched through the one dispatch-and-wait home"),
    (r"workflow-file:\s*wing-commander-shared-pr-reviewer\.yml", "the gate dispatches the shared reviewer"),
    (r"wc_lifecycle_final_round\.py read\b", "the review job reads the confirmed shared round"),
    (r"wc_lifecycle_final_round\b[\s\S]*\"dispose\"", "disposition runs the shared round's disposition"),
)
REQUIRED_IN_HELPER = (
    (r"confirmed_from_github\(", "the gate reads only confirmed shared records"),
    (r"evaluate_shared\(", "the not-converging rules read the shared records"),
    (r"round_state\(", "the budget is the shared reviewer's one budget check"),
)


def _strip_comments(text):
    """Workflow text without its comment lines: a comment may name what was
    removed; only code counts."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _strip_py_comments(text):
    out = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            continue
        out.append(line)
    # Docstrings name the old forms to say they are gone.
    return re.sub(r'"""[\s\S]*?"""', '""', "\n".join(out))


def check_texts(workflow_text, helper_text):
    problems = []
    wf = _strip_comments(workflow_text)
    for pattern, what in FORBIDDEN_IN_WORKFLOW:
        if re.search(pattern, wf):
            problems.append("lifecycle-review-gate.yml: {0} is back ({1})".format(what, pattern))
    for pattern, what in REQUIRED_IN_WORKFLOW:
        if not re.search(pattern, wf):
            problems.append("lifecycle-review-gate.yml: missing -- {0}".format(what))
    helper = _strip_py_comments(helper_text)
    for pattern, what in FORBIDDEN_IN_HELPER:
        if re.search(pattern, helper):
            problems.append("wc_lifecycle_final_round.py: {0} is back ({1})".format(what, pattern))
    for pattern, what in REQUIRED_IN_HELPER:
        if not re.search(pattern, helper):
            problems.append("wc_lifecycle_final_round.py: missing -- {0}".format(what))
    return problems


def check_identity(module):
    """The helper, run: a reworded finding with the same shared id is the
    same pending fold, and a new id is a new one."""
    record = {"round": 2, "head_sha": "a" * 40, "verdict": "findings", "findings": [],
              "purpose": {"unmet": []},
              "open_set": [{"id": "F1-1", "status": "upheld", "in_scope": True, "title": "Reworded words"},
                           {"id": "F2-1", "status": "upheld", "in_scope": True, "title": "Original words"}]}
    data = {"record": record, "verdict": "findings", "confirmed": [record]}
    tasks = "- [ ] Review finding [F1-1]: Original words\n"
    out, section, _ = module.dispose(data, tasks, "1", "origin/main", ROOT)
    problems = []
    if out.get("pending-open") != "1":
        problems.append("wc_lifecycle_final_round.dispose: a reworded finding with its shared id is not "
                        "the same pending fold (pending-open={0})".format(out.get("pending-open")))
    if not any("[F2-1]" in s for s in section) or any("[F1-1]" in s for s in section):
        problems.append("wc_lifecycle_final_round.dispose: folds are not keyed by the shared finding id")
    return problems


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def run(workflow_text=None, helper_text=None, module=None):
    workflow_text = _read(WORKFLOW) if workflow_text is None else workflow_text
    helper_text = _read(HELPER) if helper_text is None else helper_text
    if module is None:
        sys.path.insert(0, HERE)
        import wc_lifecycle_final_round as module  # noqa: E402
    return check_texts(workflow_text, helper_text) + check_identity(module)


# (name, file, transform): each reintroduces one old form and must fail.
MUTATIONS = (
    ("the fingerprint identity is imported again", "workflow",
     lambda t: t.replace("import wc_lifecycle_final_round",
                         "import wc_lifecycle_final_round\n          from wc_review_finding_fingerprint import fingerprint", 1)),
    ("the folded ledger is written again", "workflow",
     lambda t: t.replace("--findings-open \"${FINDINGS_OPEN:-0}\" \\",
                         "--findings-open \"${FINDINGS_OPEN:-0}\" --folded-fingerprints \"$F\" \\", 1)),
    ("a gate-own round record is posted again", "workflow",
     lambda t: t.replace("import wc_lifecycle_final_round",
                         "import wc_lifecycle_final_round\n          from wc_convergence import round_record_marker", 1)),
    ("the gate re-arms from its own records again", "workflow",
     lambda t: t.replace("wc_lifecycle_final_round.py select \\",
                         "wc_convergence.py rearmed \\", 1)),
    ("the gate runs its own reviewer agent again", "workflow",
     lambda t: t.replace("uses: ./.wc-pristine-repo/.github/actions/wing-commander-dispatch-and-wait",
                         "uses: anthropics/claude-code-action@v1", 1)),
    ("the shared reviewer is no longer dispatched", "workflow",
     lambda t: t.replace("workflow-file: wing-commander-shared-pr-reviewer.yml",
                         "workflow-file: some-other-reviewer.yml", 1)),
    ("the helper reads unconfirmed records", "helper",
     lambda t: t.replace("sr.confirmed_from_github(", "sr.parse_records(", 1)),
    ("the helper feeds convergence from the old records", "helper",
     lambda t: t.replace("evaluate_shared(confirmed", "evaluate(read_round_records(confirmed)", 1)),
    ("the helper computes title-and-file identity", "helper",
     lambda t: t.replace("import wc_shared_review as sr",
                         "import wc_shared_review as sr\nfrom wc_review_finding_fingerprint import fingerprint", 1)),
)


class _TitleKeyed:
    """A helper that keys folds by title, as the old gate did."""

    @staticmethod
    def dispose(data, tasks, pr, base, cwd):
        titles = [f["title"] for f in data["record"]["open_set"]]
        pending = [t for t in titles if t in tasks]
        return ({"pending-open": str(len(pending))},
                ["- [ ] Review finding: " + t for t in titles if t not in pending], [])


def self_test():
    failures = 0
    wf, helper = _read(WORKFLOW), _read(HELPER)
    shipped = run(wf, helper)
    if shipped:
        print("FAIL shipped files: " + "; ".join(shipped))
        failures += 1
    else:
        print("PASS shipped files are clean")
    for name, target, mutate in MUTATIONS:
        mwf, mhelper = (mutate(wf), helper) if target == "workflow" else (wf, mutate(helper))
        if (mwf, mhelper) == (wf, helper):
            print("FAIL mutation '{0}' changed nothing -- update it with the shape it targets".format(name))
            failures += 1
            continue
        if check_texts(mwf, mhelper):
            print("PASS mutation caught: " + name)
        else:
            print("FAIL mutation not caught: " + name)
            failures += 1
    if check_identity(_TitleKeyed):
        print("PASS mutation caught: folds keyed by title, not by shared id")
    else:
        print("FAIL mutation not caught: folds keyed by title, not by shared id")
        failures += 1
    print("{0} failure(s).".format(failures))
    return 1 if failures else 0


def main(argv):
    if "--self-test" in argv:
        return self_test()
    problems = run()
    for p in problems:
        print("::error::Gate 207: " + p)
    if problems:
        return 1
    print("Gate 207: lifecycle-review-gate.yml reads the shared reviewer's confirmed rounds and keeps "
          "no memory of its own.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

#!/usr/bin/env python3
"""Gate 153 -- the snapshot's guarantee is stated exactly, and still true
(spec 095 FR-007..FR-010).

WHY THIS EXISTS
---------------
`$RUNNER_TEMP/wc-pristine` and `.wc-pristine-repo` are `chmod -R a-w`. That
reads as "unalterable by the agent", and it is not: the runner user can
chmod them back, and code it runs can append to $GITHUB_ENV/$GITHUB_PATH
for every later step. Spec 095 makes the guarantee hold another way -- no
step of a job that holds the App token executes agent-authored code; the
gate suite runs in a separate credential-free job -- and FR-009/FR-010
require the comment that documents the snapshot to say exactly that,
including what it assumes about the runner. This gate holds both the
statement and the fact it states.

WHAT IT CHECKS
--------------
In board-loop.yml:
  1. the comment directly above fix-agent's "Snapshot helper scripts"
     step (the canonical statement) says which steps the guarantee covers,
     that it rests on agent code running in a separate credential-free job
     sharing no $GITHUB_ENV or $GITHUB_PATH, and the runner assumption
     (a fresh virtual machine per job; a self-hosted runner must be
     ephemeral) -- REQUIRED_PHRASES, compared with whitespace collapsed;
  2. every other job's snapshot step points at that statement.
In implement.yml, the credential-free gate-suite job's comment points at
board-loop.yml for the runner assumption (T020), and the retry leg's
gate-suite-implement-retry points at that job's header (spec 145).
In board-loop.yml and implement.yml, no job that pushes (a `git push` run:
line, or the hardened-push, publish-stranded-commits or fold-commit
composite) also runs the gate suite (wc_gate_suite_sites.suite_steps),
except a step EXEMPT_GATE_SUITE_SITES records.

--self-test runs the fixtures under fixtures/095-snapshot-statement/ (one
per failure branch, plus a passing one) and mutations of the shipped
workflows, and asserts each is caught for its own reason.

NOTE ON GATE NUMBERING: this gate was first registered as Gate 145. It is
numbered 153, not 145: 141-146 were taken by spec 110's PR #982 and 147-148
by spec 112's PR #1003, which claimed them first among the open
lifecycle branches.

Usage: python3 .github/scripts/verify-snapshot-integrity-statement.py [--self-test]
"""
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from wc_gate_suite_sites import EXEMPT_GATE_SUITE_SITES, SITES, suite_steps  # noqa: E402
from wc_regex_probe import finishes  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
FIXTURES = os.path.join(HERE, "fixtures", "095-snapshot-statement")
BOARD_LOOP = "board-loop.yml"
IMPLEMENT = "implement.yml"
CANONICAL_JOB = "fix-agent"
SNAPSHOT_STEP = "Snapshot helper scripts (before any agent runs)"
POINTER = "see the fix-agent job's \"Snapshot helper scripts\" step"
IMPLEMENT_POINTER = "-- see board-loop.yml"
RETRY_SITE = "implement-retry"
RETRY_POINTER = "for the reasons {0}'s header gives"

# (what the statement must say, phrase) -- FR-009 then FR-010.
REQUIRED_PHRASES = (
    ("covered-steps", "it covers every step of this job after this one"),
    ("rests-on", "runs in a separate credential-free job"),
    ("rests-on", "shares no filesystem, $GITHUB_ENV or $GITHUB_PATH with this one"),
    ("not-read-only", "Read-only (chmod -R a-w) is not what makes it hold"),
    ("runner-assumption", "every job gets a fresh virtual machine"),
    ("runner-assumption", "on a self-hosted runner this protection holds only if the "
                          "runner is ephemeral"),
)
PUSH_USES = ("wing-commander-hardened-push", "wing-commander-publish-stranded-commits",
             "wing-commander-fold-commit")
# A separate option argument never starts with `-` (`-C -x` reads as two
# options), so a run of options has one parse and cannot backtrack
# exponentially -- the same rule as verify-hardened-push.py's RAW_PUSH_RE.
RAW_PUSH_RE = re.compile(
    r"^[^#\n]*\bgit\s+(?:(?:-C|-c|--git-dir|--work-tree|--namespace)\s+[^-\s]\S*\s+|-\S+\s+)*push\b",
    re.MULTILINE)


def _norm(text):
    return re.sub(r"\s+", " ", text).strip()


def job_spans(text):
    """{job id: (first line index, end line index)} for top-level jobs."""
    lines = text.splitlines()
    starts = []
    in_jobs = False
    for i, line in enumerate(lines):
        if line.startswith("jobs:"):
            in_jobs = True
            continue
        if in_jobs:
            m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
            if m:
                starts.append((m.group(1), i))
            elif line and not line.startswith(" ") and not line.startswith("#"):
                in_jobs = False
    spans = {}
    for n, (job, start) in enumerate(starts):
        end = starts[n + 1][1] if n + 1 < len(starts) else len(lines)
        spans[job] = (start, end)
    return spans


def comment_above(lines, idx):
    """The contiguous `#` comment lines directly above line `idx`."""
    out = []
    i = idx - 1
    while i >= 0 and lines[i].lstrip().startswith("#"):
        out.insert(0, lines[i].lstrip()[1:].strip())
        i -= 1
    return " ".join(out)


def snapshot_comments(text):
    """{job id: (comment directly above that job's snapshot step, every
    comment line in the job up to that step)}."""
    lines = text.splitlines()
    found = {}
    for job, (start, end) in job_spans(text).items():
        for i in range(start, end):
            if lines[i].strip() == "- name: " + SNAPSHOT_STEP:
                before = " ".join(l.lstrip()[1:].strip() for l in lines[start:i]
                                  if l.lstrip().startswith("#"))
                found[job] = (comment_above(lines, i), before)
    return found


def statement_problems(text, name=BOARD_LOOP):
    problems = []
    comments = snapshot_comments(text)
    if CANONICAL_JOB not in comments:
        return ["{0}: job {1!r} has no {2!r} step to carry the statement".format(
            name, CANONICAL_JOB, SNAPSHOT_STEP)]
    canonical = _norm(comments[CANONICAL_JOB][0])
    for what, phrase in REQUIRED_PHRASES:
        if _norm(phrase) not in canonical:
            problems.append("{0}: the snapshot comment in {1!r} is missing its {2} text "
                            "({3!r}) -- FR-009/FR-010".format(name, CANONICAL_JOB, what, phrase))
    for job, (_above, before) in sorted(comments.items()):
        if job != CANONICAL_JOB and POINTER not in _norm(before):
            problems.append("{0}: job {1!r}'s snapshot step does not point at the statement "
                            "({2!r})".format(name, job, POINTER))
    return problems


def implement_pointer_problems(text, name=IMPLEMENT):
    lines = text.splitlines()
    gate_job = next((s.gate_job for s in SITES.values() if s.workflow == name), None)
    if gate_job is None:
        return []
    spans = job_spans(text)
    span = spans.get(gate_job)
    if span is None:
        return ["{0}: no job {1!r}".format(name, gate_job)]
    if IMPLEMENT_POINTER not in _norm(comment_above(lines, span[0])):
        return ["{0}: job {1!r}'s comment does not point at the runner assumption "
                "({2!r}) -- FR-010".format(name, gate_job, IMPLEMENT_POINTER)]
    # spec 145: the retry leg's separate job reaches the runner assumption
    # through the cycle job's header, which points at board-loop.yml.
    retry = SITES.get(RETRY_SITE)
    if retry is None or retry.workflow != name:
        return []
    span = spans.get(retry.gate_job)
    if span is None:
        return ["{0}: no job {1!r}".format(name, retry.gate_job)]
    pointer = RETRY_POINTER.format(gate_job)
    if pointer not in _norm(comment_above(lines, span[0])):
        return ["{0}: job {1!r}'s comment does not point at {2!r}'s header for why it is a "
                "separate job ({3!r}) -- FR-010".format(name, retry.gate_job, gate_job, pointer)]
    return []


def pushes(job):
    for step in (job or {}).get("steps") or []:
        if not isinstance(step, dict):
            continue
        if any(u in str(step.get("uses", "")) for u in PUSH_USES):
            return True
        if RAW_PUSH_RE.search(str(step.get("run", ""))):
            return True
    return False


def isolation_problems(doc, name, exempt=EXEMPT_GATE_SUITE_SITES):
    problems = []
    for job_id, job in ((doc or {}).get("jobs") or {}).items():
        steps = [k for k, _how in suite_steps(job) if (name, job_id, k) not in exempt]
        if steps and pushes(job):
            problems.append("{0}: job {1!r} runs the gate suite ({2}) and later pushes -- "
                            "agent-authored code must not run in a job that performs a "
                            "durable action (FR-007/FR-008)".format(name, job_id,
                                                                     ", ".join(steps)))
    return problems


def outcome_record_problems(doc):
    """specs/097 FR-015 across the split: fix records the job's outcome,
    but never runs when fix-agent fails, so fix-agent records that failure
    itself (a failure()-gated metrics-summary step)."""
    steps = (((doc or {}).get("jobs") or {}).get(CANONICAL_JOB) or {}).get("steps") or []
    ok = any(isinstance(st, dict) and "failure()" in str(st.get("if", ""))
             and "wing-commander-metrics-summary" in str(st.get("uses", ""))
             for st in steps)
    return [] if ok else ["{0}: job {1!r} records no run outcome when it fails, and fix "
                          "never runs to record one (specs/097 FR-015)".format(
                              BOARD_LOOP, CANONICAL_JOB)]


def check(board_text, implement_text, exempt=EXEMPT_GATE_SUITE_SITES):
    problems = statement_problems(board_text) + implement_pointer_problems(implement_text)
    try:
        problems += outcome_record_problems(yaml.safe_load(board_text))
    except yaml.YAMLError:
        pass
    for name, text in ((BOARD_LOOP, board_text), (IMPLEMENT, implement_text)):
        try:
            doc = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            problems.append("{0}: does not parse: {1}".format(name, exc))
            continue
        problems += isolation_problems(doc, name, exempt)
    return problems


def _read(name, directory=WORKFLOWS):
    with open(os.path.join(directory, name), encoding="utf-8") as fh:
        return fh.read()


def run():
    problems = check(_read(BOARD_LOOP), _read(IMPLEMENT))
    for p in problems:
        print("::error::Gate 153: " + p)
    if problems:
        return 1
    print("Gate 153: the snapshot statement names what it covers, what it rests on and "
          "the runner it assumes, and no job that runs the gate suite pushes.")
    return 0


FIXTURE_CASES = (
    ("good.yml", None),
    ("missing-covered-steps.yml", "covered-steps"),
    ("missing-runner-assumption.yml", "runner-assumption"),
    ("agent-code-pushes.yml", "later pushes"),
    ("missing-pointer.yml", "does not point at the statement"),
)


def self_test():
    failures = []
    implement_text = _read(IMPLEMENT)
    for name, expect in FIXTURE_CASES:
        text = _read(name, FIXTURES)
        got = statement_problems(text, name) + isolation_problems(yaml.safe_load(text), name)
        if expect is None and got:
            failures.append("fixture {0} should pass: {1}".format(name, got))
        elif expect is not None and not any(expect in p for p in got):
            failures.append("fixture {0} not caught for {1!r}: {2}".format(name, expect, got))
        else:
            print("note: fixture {0}: {1}".format(name, got[0] if got else "passes"))
    board = _read(BOARD_LOOP)
    shipped = check(board, implement_text)
    if shipped:
        failures += ["the shipped workflows already fail: " + p for p in shipped]

    mutations = (
        ("the self-hosted runner sentence is reworded",
         board.replace("on a self-hosted runner this protection", "on some runner this", 1),
         implement_text, None, "runner-assumption"),
        ("the covered-steps sentence is reworded",
         board.replace("it covers every step of this job after this one",
                       "it covers this job", 1), implement_text, None, "covered-steps"),
        ("review's pointer is dropped",
         board.replace("# to. #583: see the fix-agent job's \"Snapshot helper scripts\" step.",
                       "# to. #583.", 1), implement_text, None, "does not point"),
        ("implement's gate job loses its pointer", board,
         implement_text.replace("separate job, and the runner it assumes -- see board-loop.yml.",
                                "separate job, and the runner it assumes.", 1),
         None, "does not point at the runner assumption"),
        ("the retry's gate job pushes", board,
         implement_text.replace("      - name: Run the retry-start gate suite (credential-free)\n",
                                "      - name: Push\n        run: git push origin HEAD\n"
                                "      - name: Run the retry-start gate suite (credential-free)\n", 1),
         None, "later pushes"),
        ("the retry's gate job loses its pointer at the cycle job's header", board,
         implement_text.replace("for the\n  # reasons gate-suite-implement-cycle's header gives",
                                "for its\n  # own reasons", 1),
         None, "'gate-suite-implement-retry''s comment does not point"),
        ("the retry's gate job runs the hardened push", board,
         implement_text.replace("      - name: Run the retry-start gate suite (credential-free)\n",
                                "      - name: Publish\n        uses: ./.wing-commander-pipeline/"
                                ".github/actions/wing-commander-hardened-push\n"
                                "      - name: Run the retry-start gate suite (credential-free)\n", 1),
         None, "job 'gate-suite-implement-retry' runs the gate suite"),
        ("fix-agent stops recording its own failure",
         board.replace("      - name: Record run outcome (fix, fixer job failed)\n        if: failure()",
                       "      - name: Record run outcome (fix, fixer job failed)\n        if: always()", 1),
         implement_text, None, "records no run outcome when it fails"),
    )
    for label, btext, itext, exempt, expect in mutations:
        got = check(btext, itext, EXEMPT_GATE_SUITE_SITES if exempt is None else exempt)
        if any(expect in p for p in got):
            print("note: mutation caught ({0})".format(label))
        else:
            failures.append("mutation {0!r} not caught for {1!r}: {2}".format(label, expect, got))
    for cmd in ("git push origin HEAD", '  git -C "$d" push', "git -c k=v push", "git -C -x push"):
        if not RAW_PUSH_RE.search(cmd):
            failures.append("`{0}` not recognised as a push".format(cmd))
    for cmd in ("# git push", "git pushd", "echo done"):
        if RAW_PUSH_RE.search(cmd):
            failures.append("`{0}` misread as a push".format(cmd))
    if not finishes(RAW_PUSH_RE, "git " + "-C -! " * 40):
        failures.append("RAW_PUSH_RE takes unbounded time on a long run of git options")
    for f in failures:
        print("::error::Gate 153 self-test: " + f)
    if failures:
        return 1
    print("Gate 153 self-test: {0} fixture(s) and {1} mutation(s), each caught for its own "
          "reason.".format(len(FIXTURE_CASES), len(mutations)))
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv[1:] else run())

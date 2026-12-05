#!/usr/bin/env python3
"""Gate 206 -- no workflow or composite action file nears GitHub's size limit.

WHY THIS EXISTS
---------------
GitHub refuses to start a workflow whose file is over its size limit,
which the evidence puts at 512,000 bytes. It refuses at startup, before any
job, so nothing in the workflow runs to say so: a dispatch is a
startup_failure, a push makes an empty failed run, and a schedule makes no
run at all. actionlint and every other gate pass on such a file.
board-loop.yml ran at 505,621 bytes; the merge of #1530 (482db821) took it
to 516,111, and the board loop stopped until its largest select-job step
bodies moved into .github/scripts/board-loop-steps/ (read back in place by
wc_workflow_step_scripts.py for the gates that read them).

WHAT IT CHECKS
--------------
Every file in .github/workflows/ (*.yml, *.yaml) and every action.yml /
action.yaml under .github/actions/ (any depth) is at most LIMIT (490,000)
bytes: 22,000 below GitHub's limit, so the warning comes a few changes
before the outage, not with it. A file over the limit fails with its path,
its size and the 512,000-byte GitHub limit. A file within
WARN_MARGIN of LIMIT gets a note, not a failure.

To shrink a workflow, move a self-contained `run:` body into a step script
(see wc_workflow_step_scripts.py) or a composite under .github/actions/.
So that a step script stays one step's body, it also fails a step-script
call whose script is missing, a step script no workflow calls, and one
called from more than one step, and a step script holding a `${{ }}`
expression, which GitHub never expands outside a workflow's own text.

--self-test writes a synthetic oversize workflow and a synthetic oversize
composite into a scratch tree and asserts each fails, and that a file at
exactly LIMIT passes; it also asserts a missing, an uncalled, a
twice-called and an expression-holding step script each fail, and runs
wc_workflow_step_scripts.py's own self-test.

Usage: python3 .github/scripts/verify-workflow-size.py [--self-test]
"""
import glob
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_workflow_step_scripts as wss  # noqa: E402

GITHUB_LIMIT = 512000
LIMIT = 490000
WARN_MARGIN = 20000


def checked_files(root="."):
    files = []
    for pattern in ("*.yml", "*.yaml"):
        files += glob.glob(os.path.join(root, ".github", "workflows", pattern))
    for name in ("action.yml", "action.yaml"):
        files += glob.glob(os.path.join(root, ".github", "actions", "**", name), recursive=True)
    return sorted(files)


def size_problems(root="."):
    """(failures, notes, checked) over every checked file under root."""
    failures, notes = [], []
    files = checked_files(root)
    for path in files:
        size = os.path.getsize(path)
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        if size > LIMIT:
            failures.append(
                "::error file={0}::Gate 206: {0} is {1:,} bytes, over this gate's {2:,}-byte "
                "limit; GitHub refuses to start a workflow over {3:,} bytes (no run, or a "
                "startup_failure, and no error from any other gate). Move a self-contained "
                "`run:` body into a step script or a composite.".format(rel, size, LIMIT, GITHUB_LIMIT))
        elif size > LIMIT - WARN_MARGIN:
            notes.append("note: Gate 206: {0} is {1:,} bytes, within {2:,} of this gate's "
                         "{3:,}-byte limit (GitHub's is {4:,}).".format(
                             rel, size, LIMIT - size, LIMIT, GITHUB_LIMIT))
    return failures, notes, len(files)


def step_script_problems(root="."):
    """Every step-script call resolves, and every step script is called once."""
    problems, calls = [], {}
    for path in checked_files(root):
        rel = os.path.relpath(path, root).replace(os.sep, "/")
        with open(path, encoding="utf-8") as fh:
            for line, name in wss.step_script_calls(fh.read()):
                calls.setdefault(name, []).append("{0}:{1}".format(rel, line))
                if not os.path.isfile(wss.step_script_path(name, root)):
                    problems.append("::error file={0},line={1}::Gate 206: calls step script {2}, which "
                                    "does not exist".format(rel, line, name))
    step_dir = os.path.join(root, wss.STEP_SCRIPT_DIR)
    for name in sorted(os.listdir(step_dir)) if os.path.isdir(step_dir) else []:
        where = calls.get(name, [])
        if not where:
            problems.append("::error::Gate 206: step script {0}/{1} is called by no workflow step".format(
                wss.STEP_SCRIPT_DIR.replace(os.sep, "/"), name))
        else:
            with open(os.path.join(step_dir, name), encoding="utf-8") as fh:
                body = fh.read()
            if "${{" in body:
                problems.append("::error file={0}/{1},line={2}::Gate 206: step script {1} holds a "
                                "`${{{{ }}}}` expression, which GitHub expands only in a workflow's own "
                                "`run:` text: here it reaches bash as literal text. Pass the value "
                                "through the step's env: instead".format(
                                    wss.STEP_SCRIPT_DIR.replace(os.sep, "/"), name,
                                    body[:body.index("${{")].count("\n") + 1))
        if where and len(where) > 1:
            problems.append("::error::Gate 206: step script {0} is called from {1} steps ({2}); a step "
                            "script is one step's body -- share logic through a composite".format(
                                name, len(where), ", ".join(where)))
    return problems


def self_test():
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        wf_dir = os.path.join(tmp, ".github", "workflows")
        act_dir = os.path.join(tmp, ".github", "actions", "_shared", "deep")
        os.makedirs(wf_dir)
        os.makedirs(act_dir)

        def write(path, size):
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write("#" * (size - 1) + "\n")

        write(os.path.join(wf_dir, "ok.yml"), LIMIT)
        got, _notes, checked = size_problems(tmp)
        if got or checked != 1:
            failures += 1
            print("self-test: a workflow at exactly {0} bytes failed, or was not checked: {1}".format(LIMIT, got))
        for label, path in (("workflow", os.path.join(wf_dir, "big.yaml")),
                            ("composite", os.path.join(act_dir, "action.yml"))):
            write(path, GITHUB_LIMIT + 1)
            got, _notes, _checked = size_problems(tmp)
            want = os.path.relpath(path, tmp).replace(os.sep, "/")
            if len(got) != 1 or want not in got[0] or "512,000" not in got[0] or "{0:,}".format(GITHUB_LIMIT + 1) not in got[0]:
                failures += 1
                print("self-test: an oversize {0} was not failed with its path, size and "
                      "GitHub's limit: {1}".format(label, got))
            else:
                print("self-test: an oversize {0} fails: {1}".format(label, got[0]))
            os.remove(path)
        step_dir = os.path.join(tmp, wss.STEP_SCRIPT_DIR)
        os.makedirs(step_dir)
        call = "      - run: bash -e .github/scripts/board-loop-steps/{0}\n"
        cases = (
            ("a missing step script", ["j-a.sh"], {}, "does not exist"),
            ("an uncalled step script", [], {"j-b.sh": ""}, "called by no workflow step"),
            ("a twice-called step script", ["j-c.sh", "j-c.sh"], {"j-c.sh": ""}, "called from 2 steps"),
            ("a step script holding a ${{ }} expression", ["j-d.sh"],
             {"j-d.sh": "set -u\njq -n '\"${{ github.ref }}\"'\n"}, "literal text"),
        )
        for label, called, present, want in cases:
            for name in os.listdir(step_dir):
                os.remove(os.path.join(step_dir, name))
            for name, body in present.items():
                with open(os.path.join(step_dir, name), "w", encoding="utf-8") as fh:
                    fh.write(body)
            with open(os.path.join(wf_dir, "ok.yml"), "w", encoding="utf-8") as fh:
                fh.write("jobs:\n  j:\n    steps:\n" + "".join(call.format(n) for n in called))
            got = step_script_problems(tmp)
            if len(got) != 1 or want not in got[0]:
                failures += 1
                print("self-test: {0} was not failed: {1}".format(label, got))
            else:
                print("self-test: {0} fails: {1}".format(label, got[0]))
    if wss._self_test():
        failures += 1
    print("Gate 206 self-test: {0} failure(s).".format(failures))
    return 1 if failures else 0


def main(argv):
    if argv[1:] == ["--self-test"]:
        return self_test()
    if argv[1:]:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    failures, notes, checked = size_problems(".")
    failures += step_script_problems(".")
    for line in notes + failures:
        print(line)
    if not checked:
        print("::error::Gate 206: no workflow or composite action found -- run from the repository root.")
        return 1
    print("Gate 206: {0} workflow/composite file(s) checked against {1:,} bytes "
          "(GitHub's limit {2:,}); {3} failure(s).".format(checked, LIMIT, GITHUB_LIMIT, len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

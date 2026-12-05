#!/usr/bin/env python3
"""The one home for reading a workflow whose step bodies live in step scripts.

WHY THIS EXISTS
---------------
GitHub refuses to start a workflow file over 512,000 bytes (gate
verify-workflow-size.py). board-loop.yml crossed that line, so the largest
`run:` bodies of its select job moved, byte for byte, into
.github/scripts/board-loop-steps/<job>-<step>.sh, and the step now reads

    run: bash -e .github/scripts/board-loop-steps/<job>-<step>.sh

`bash -e` is the shell GitHub runs an unspecified-shell `run:` body with on
Linux (`bash -e {0}`), so the body runs exactly as it did inline: the same
env, outputs, exit codes and step id. A step script is still that step's
body: "this file", "this workflow" and "above" in its comments mean the
workflow that calls it, and it is edited as the step is (Gate 206 fails a
step script nothing calls, or one two steps call).

The gates that read those bodies (by step id, by literal, by mutation)
read the workflow through read_workflow_text() / load_workflow(), which
put each moved body back in place, so the text a gate sees is the text the
file held before the move, byte for byte. A gate that opens the file
itself would see only the one-line call; any gate that reads a moved
step's body must read through this module.

A step script under a job whose working tree an agent can write (fix,
review, readiness, ...) would be called from the pristine snapshot
("$RUNNER_TEMP/wc-pristine/scripts/board-loop-steps/..."), never from the
working tree; both spellings expand here.

Usage: python3 .github/scripts/wc_workflow_step_scripts.py --self-test
       python3 .github/scripts/wc_workflow_step_scripts.py --expand <workflow>
"""
import os
import re
import sys
import tempfile

STEP_SCRIPT_DIR = os.path.join(".github", "scripts", "board-loop-steps")
_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(os.path.dirname(_HERE))

# One `run:` line that calls a step script, as the move writes it.
CALL_RE = re.compile(
    r'^(?P<indent>[ ]*)(?P<dash>- )?run: bash -e '
    r'(?P<q>"?)(?:\.github/scripts/|\$RUNNER_TEMP/wc-pristine/scripts/)'
    r'board-loop-steps/(?P<name>[A-Za-z0-9._-]+\.sh)(?P=q)[ ]*$')


def _root_for(path):
    """The repository root a workflow path lives in (<root>/.github/workflows/x),
    or this checkout's when there is no path. Never this checkout's for a
    workflow elsewhere: a tree without the step scripts its workflow calls
    (another commit's, extracted without them) fails to expand, rather than
    reading today's scripts as that tree's."""
    if path:
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path))))
    return _REPO_ROOT


def step_script_path(name, root=None):
    return os.path.join(root or _REPO_ROOT, STEP_SCRIPT_DIR, name)


def step_script_relpath(run):
    """The repo-relative path (forward slashes) of the step script a parsed
    `run:` value calls, or None when it calls none."""
    match = CALL_RE.match("run: " + str(run).rstrip("\n")) if isinstance(run, str) else None
    if not match:
        return None
    return "{0}/{1}".format(STEP_SCRIPT_DIR.replace(os.sep, "/"), match.group("name"))


def step_script_body(run, path=None):
    """The body of the step script a parsed `run:` value calls, read from
    the repository `path` (a workflow) lives in; None when run calls none."""
    match = CALL_RE.match("run: " + str(run).rstrip("\n")) if isinstance(run, str) else None
    if not match:
        return None
    with open(step_script_path(match.group("name"), _root_for(path)), encoding="utf-8") as fh:
        return fh.read()


def inline_step_bodies(doc, path=None):
    """Put each moved body back into an already-parsed workflow `doc` in
    place, for a gate whose loader keeps its own source lines (the call's
    line stands for the body's). Returns doc."""
    for job in ((doc or {}).get("jobs") or {}).values():
        for step in (job.get("steps") or []) if isinstance(job, dict) else []:
            if isinstance(step, dict):
                body = step_script_body(step.get("run"), path)
                if body is not None:
                    step["run"] = body
    return doc


def step_script_calls(text):
    """[(line_number, script_name)] for every step-script call in text."""
    return [(n, m.group("name")) for n, line in enumerate(text.split("\n"), 1)
            for m in [CALL_RE.match(line)] if m]


def expand_text(text, root=None):
    """text with every step-script call replaced by its `run: |` body.

    Raises FileNotFoundError when a called script is missing: a gate must
    never read a call it cannot expand as an empty body."""
    out = []
    for line in text.split("\n"):
        match = CALL_RE.match(line)
        if not match:
            out.append(line)
            continue
        indent = match.group("indent") + ("  " if match.group("dash") else "")
        with open(step_script_path(match.group("name"), root), encoding="utf-8") as fh:
            body = fh.read()
        out.append(match.group("indent") + (match.group("dash") or "") + "run: |")
        body_indent = indent + "  "
        for body_line in body[:-1].split("\n") if body.endswith("\n") else body.split("\n"):
            out.append(body_indent + body_line if body_line else "")
    return "\n".join(out)


def read_workflow_text(path):
    """The workflow's text with every moved step body back in place."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    return expand_text(text, _root_for(path))


def load_workflow(path):
    import yaml
    return yaml.safe_load(read_workflow_text(path)) or {}


def _self_test():
    import yaml
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, STEP_SCRIPT_DIR))
        os.makedirs(os.path.join(tmp, ".github", "workflows"))
        with open(os.path.join(tmp, STEP_SCRIPT_DIR, "j-s.sh"), "w", encoding="utf-8") as fh:
            fh.write("set -uo pipefail\nif true; then\n  echo x\n\n  echo y\nfi\n")
        inline = ("jobs:\n  j:\n    steps:\n      - id: s\n        run: |\n          set -uo pipefail\n"
                  "          if true; then\n            echo x\n\n            echo y\n          fi\n"
                  "      - run: echo z\n")
        moved = ("jobs:\n  j:\n    steps:\n      - id: s\n"
                 "        run: bash -e .github/scripts/board-loop-steps/j-s.sh\n      - run: echo z\n")
        wf = os.path.join(tmp, ".github", "workflows", "w.yml")
        with open(wf, "w", encoding="utf-8") as fh:
            fh.write(moved)
        if read_workflow_text(wf) != inline:
            failures += 1
            print("::error::wc_workflow_step_scripts: a moved body does not expand back byte for byte")
        if load_workflow(wf) != yaml.safe_load(inline):
            failures += 1
            print("::error::wc_workflow_step_scripts: the expanded workflow does not parse as the inline one")
        pristine = moved.replace(".github/scripts/", '"$RUNNER_TEMP/wc-pristine/scripts/').replace(
            "j-s.sh\n", 'j-s.sh"\n', 1)
        if expand_text(pristine, tmp) != inline:
            failures += 1
            print("::error::wc_workflow_step_scripts: the pristine-snapshot spelling does not expand")
        if step_script_body("bash -e .github/scripts/board-loop-steps/j-s.sh\n", wf) != (
                yaml.safe_load(inline)["jobs"]["j"]["steps"][0]["run"]):
            failures += 1
            print("::error::wc_workflow_step_scripts: step_script_body() does not read the moved body")
        with open(wf, encoding="utf-8") as fh:
            parsed = yaml.safe_load(fh)
        if inline_step_bodies(parsed, wf) != yaml.safe_load(inline):
            failures += 1
            print("::error::wc_workflow_step_scripts: inline_step_bodies() does not put the moved body back")
        if step_script_relpath("bash -e .github/scripts/board-loop-steps/j-s.sh\n") != (
                ".github/scripts/board-loop-steps/j-s.sh") or step_script_relpath("echo z\n") is not None:
            failures += 1
            print("::error::wc_workflow_step_scripts: step_script_relpath() does not name the called script")
        if step_script_body("echo z\n", wf) is not None:
            failures += 1
            print("::error::wc_workflow_step_scripts: step_script_body() read a body for an inline run")
        try:
            expand_text(moved.replace("j-s.sh", "missing.sh"), tmp)
        except FileNotFoundError:
            pass
        else:
            failures += 1
            print("::error::wc_workflow_step_scripts: a call to a missing script expanded silently")
    print("wc_workflow_step_scripts self-test: {0} failure(s)".format(failures))
    return 1 if failures else 0


def main(argv):
    if argv[1:] == ["--self-test"]:
        return _self_test()
    if len(argv) == 3 and argv[1] == "--expand":
        sys.stdout.write(read_workflow_text(argv[2]))
        return 0
    print(__doc__.strip().splitlines()[-2].strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))

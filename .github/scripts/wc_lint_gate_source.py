#!/usr/bin/env python3
"""Shared extraction of a lint-workflows.yml gate's python source, drift-free.

Seven self-tests (Gate 6, 7, 12, 15, 16, 22, 186) each carried their own copy
of the same ~25 lines: find the non-self-test step named "Gate N", then
return the source between its `python3 - <<'PYEOF' ... PYEOF` markers.
Running the SHIPPED gate rather than a copy of it is the whole point (Gate 5
exists because a copy sat green for weeks while checking a filter that did
not ship); the extraction plumbing does not need seven copies to promise it.

Gate 18 is deliberately not a caller: its source moved out of the workflow
heredoc into a checked-in script (#213), so its "extraction" is just reading
that file.

Usage:
  from wc_lint_gate_source import extract_gate_step
  extract_gate_step("Gate 15")
"""
import io
import os
import re
import sys

import yaml

LINT_WORKFLOW = ".github/workflows/lint-workflows.yml"
# A third heredoc grammar exists beside these two markers:
# verify-gate-wiring.py's PY_HEREDOC_RE recognizes the same inline-python
# step shape for its own registry. The grammars are checked independently
# and both fail loudly on a shape they no longer recognize, so drift
# between them cannot pass silently — but a change to either belongs in
# both places.
HEREDOC_OPEN = "python3 - <<'PYEOF'"
HEREDOC_CLOSE = "PYEOF"


def extract_gate_step(step_prefix, path=LINT_WORKFLOW):
    """Return a gate's python source, read out of its shipped workflow step.

    Collects every step in `path` whose name starts with `step_prefix` and
    does not contain "self-test", and returns the source between the heredoc
    markers of the ONE such step carrying a heredoc. `step_prefix` must be
    unique among non-self-test steps: two unrelated features each once
    landed a "Gate 22" and a "Gate 23" (the later two are Gates 185 and 186
    since #889), so those callers pass a longer prefix ("Gate 22 — every
    job") naming their gate unambiguously; two heredoc-bearing matches
    refuse loudly. Error text names the caller as "verify-" + the prefix's
    "Gate N" head, which is every verifier's filename but verify-gate-23.py's
    (Gate 186's self-test lives there).
    """
    head = re.match(r"Gate \d+", step_prefix)
    caller = ("verify-" + head.group(0).lower().replace(" ", "-")
              if head else "verify-" + step_prefix.lower().replace(" ", "-"))
    wf = yaml.safe_load(io.open(path, encoding="utf-8")) or {}
    matched = extracted = 0
    source = None
    for job in (wf.get("jobs") or {}).values():
        for step in (job or {}).get("steps") or []:
            name = (step or {}).get("name", "")
            if not (name.startswith(step_prefix) and "self-test" not in name):
                continue
            matched += 1
            lines = str(step.get("run") or "").splitlines()
            try:
                start = next(i for i, l in enumerate(lines)
                             if l.strip() == HEREDOC_OPEN)
                end = next(i for i, l in enumerate(lines)
                           if i > start and l.strip() == HEREDOC_CLOSE)
            except StopIteration:
                continue
            extracted += 1
            source = "\n".join(lines[start + 1:end]) + "\n"
    if matched == 0:
        sys.exit(f"::error file={path}::{caller} could not find a step named "
                 f"{step_prefix!r}. If it was renamed, update this script and "
                 f"the workflow together.")
    if extracted == 0:
        sys.exit(f"::error file={path}::{caller} found {matched} {step_prefix} "
                 f"step(s) but none holds the {HEREDOC_OPEN} ... {HEREDOC_CLOSE} "
                 f"block it keys on — the step's shape has changed.")
    if extracted > 1:
        sys.exit(f"::error file={path}::{caller} found {extracted} {step_prefix} "
                 f"steps each holding a {HEREDOC_OPEN} heredoc — ambiguous; this "
                 f"extractor cannot know which gate's source to self-test. "
                 f"Rename one step or teach the callers full step names.")
    return source


def case_env():
    """The environment to run an extracted gate in a temp case directory.

    A gate may import a shared module from .github/scripts relative to its
    working directory (Gates 7, 22 and 186 read the unpublished-callables
    registry through wc_published_stages). A case directory has no
    .github/scripts, so this puts the repository's own on PYTHONPATH; the
    gate still reads the case directory's files."""
    here = os.path.dirname(os.path.abspath(__file__))
    rest = os.environ.get("PYTHONPATH")
    return dict(os.environ, PYTHONPATH=here + (os.pathsep + rest if rest else ""))


def opt_in_problems(lint_wf, script, opt_in, consequence):
    """Problems with the lint-only opt-in that makes `script`'s environment-
    dependent check required on the lint runner and a skip note elsewhere
    (#1235: Gate 171's isolation proof; Gate 179's analyser). Every step of
    `lint_wf` (parsed lint-workflows.yml) that runs `script` without
    --self-test must set `opt_in: "true"` in the workflow, job or step
    env:, or the lint run would quietly skip what it is there to require.
    `consequence` finishes the sentence "so the lint run would ..."."""
    steps = []
    for job in ((lint_wf or {}).get("jobs") or {}).values():
        for step in (job or {}).get("steps") or []:
            run = str((step or {}).get("run") or "")
            if script in run and "--self-test" not in run:
                env = {}
                for block in ((lint_wf or {}).get("env"), (job or {}).get("env"),
                              step.get("env")):
                    # GitHub passes an unquoted YAML true as the string "true".
                    env.update({str(k): "true" if v is True else str(v)
                                for k, v in (block or {}).items()})
                steps.append((str(step.get("name") or "(unnamed step)"), env))
    if not steps:
        return ["lint-workflows.yml no longer runs " + script]
    return ["lint-workflows.yml step '{0}' does not set {1}: \"true\", so the lint run "
            "would {2}".format(name, opt_in, consequence)
            for name, env in steps if env.get(opt_in) != "true"]

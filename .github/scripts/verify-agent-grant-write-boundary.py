#!/usr/bin/env python3
"""Gate -- no agent grant can write under a protected path or apply a label
(specs/146-agent-grant-write-boundary, FR-001..FR-010, contracts/
agent-grant-boundary-gate.md).

    python3 .github/scripts/verify-agent-grant-write-boundary.py
    python3 .github/scripts/verify-agent-grant-write-boundary.py --fixtures
    python3 .github/scripts/verify-agent-grant-write-boundary.py --self-test

It resolves each agent step's EFFECTIVE grant, not the literal text: the
`default-allowed-tools` of a `wing-commander-tool-args` step (or the
`--allowedTools` of an inline `claude_args`), minus every entry the same
step's own denies (`default-disallowed-tools`, `always-deny-tools`, or
`--disallowedTools`) name verbatim. Then it applies five checks:

1. Git (FR-001/003): no raw `git log`/`git diff`/`git show`, bare `Bash` or
   `Bash(git:*)`. Each takes `--output=<path>`, which writes under `.git/`.
   The one trusted form is the pristine wrapper
   `python3 -I <trusted path>/git_read.py:*`; a look-alike path fails.
2. Act routes (FR-004/006): pr-conversation.yml's act grant holds no
   `gh issue create`, `gh issue edit`, `gh label create`, `gh api`,
   `gh pr edit`, and a `gh pr create` only beside the label denies.
3. spec-request (FR-006): no agent grant in any workflow holds a command
   that can put a label on an issue (`gh issue create`/`edit`,
   `gh label create`, `gh api`, bare `gh`). PR-label grants are ignored by
   this check only.
4. Root denies (FR-008): rendering `wing-commander-tool-args` for a root
   lifecycle (empty project) with a `no-write-paths` that omits a protected
   path still yields `Edit(<path>**)` and `Write(<path>**)` for all three,
   once each.
5. Filing label (FR-005, bl-cd9207b6): no step that calls the
   `wing-commander-act-file-issue` composite passes `label: spec-request`.
   The deterministic new-spec filing step files a `spec-proposal`; only the
   owner applies spec-request, which starts intake.

Agent steps holding a raw git log/diff/show grant when this gate was written
(T002; each is closed by the same change): board-loop.yml (two write steps),
clarify.yml, cleanup.yml, finalize.yml, implement.yml (two steps),
intake.yml, plan.yml (two steps), pr-conversation.yml (act), rebase.yml (two
steps, `git diff` only), tasks.yml (two steps).

Accepted residual gap: a broad adopter grant (bare `Bash`, `Bash(git:*)`,
`Bash(gh:*)`) added through `extra-allowed-tools` is not stopped by prefix
denies; the repo-owned grants are what this gate reads.

Fixtures (`.github/scripts/fixtures/agent-grant-write-boundary/<name>/`):
each directory holds workflow files (named as in `.github/workflows/`) or
an `action.yml` for check 4. `pass-*` must pass; every other must fail.

NOTE ON GATE NUMBERING: first registered as Gate 195; renumbered to 200
because spec 136's gate took 195 on main first.
"""
import glob
import os
import re
import shutil
import sys
import tempfile

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from wc_shell_harness import resolve_bash, run_step, step_shell  # noqa: E402

WORKFLOWS = os.path.join(ROOT, ".github", "workflows")
TOOL_ARGS = os.path.join(ROOT, ".github", "actions", "wing-commander-tool-args",
                         "action.yml")
FIXTURES = os.path.join(HERE, "fixtures", "agent-grant-write-boundary")
COMPOSE_STEP = "Compose tool args"

# Global options (`--no-pager`, `-c k=v` is not matched) may sit before the
# subcommand.
# Each option starts with a word character after its dashes, so a run of
# dashes splits only one way (CodeQL py/redos on the earlier `--?[\w-]+`).
GIT_RAW = re.compile(
    r"^Bash\(git\s+(?:(?:-[Cc]|--git-dir|--work-tree|--namespace)"
    r"(?:\s+[^\s-]\S*|=\S+)\s+|--?\w[\w-]*\s+)*(log|diff|show)\b")
GIT_BROAD = re.compile(r"^Bash\(git(:\*| \*|\*)?\)$")
WRAPPER = re.compile(
    r"^Bash\(python3 -I (\.wing-commander-pipeline/\.github/scripts|"
    r"\.github/scripts|\$\{\{ runner\.temp \}\}/wc-pristine/scripts)/"
    r"git_read\.py(:\*)?\)$")
GIT_WRAPPER_LIKE = re.compile(r"git_read\.py")
LABEL_WRITES = ("gh issue create", "gh issue edit", "gh label create",
                "gh api")
PR_LABEL_WRITES = ("gh pr edit",)
PR_CREATE = "gh pr create"
PR_CREATE_DENIES = ("Bash(gh pr create*--label*)", "Bash(gh pr create*-l *)",
                    "Bash(gh pr create*-l?*)")
PROTECTED_PATHS = (".claude/", ".git/", ".wing-commander-pipeline/")


def split(csv):
    return [e.strip() for e in (csv or "").split(",") if e.strip()]


def bash_prefix(entry):
    """The command text of a `Bash(...)` entry without its wildcard tail,
    or None for any other tool."""
    if not (entry.startswith("Bash(") and entry.endswith(")")):
        return None
    cmd = entry[5:-1]
    for tail in (":*", " *"):
        if cmd.endswith(tail):
            cmd = cmd[:-len(tail)]
    return cmd.rstrip("*").strip()


def flag_value(args, flag):
    """The value of a CLI flag in a claude_args string, whether it is
    double-quoted, single-quoted or a bare word; "" when absent."""
    m = re.search(re.escape(flag) + r'''\s+(?:"([^"]*)"|'([^']*)'|(\S+))''',
                  args)
    if not m:
        return ""
    return next(g for g in m.groups() if g is not None)


def under(prefix, names):
    """True when a Bash command prefix is one of `names` or a narrower form
    of one (`gh api graphql`, `gh issue edit 5`)."""
    if prefix is None:
        return False
    return any(prefix == n or prefix.startswith(n + " ")
               # A parent group grant (`gh issue`, `gh label`) holds the write.
               or n.startswith(prefix + " ") for n in names)


def grants(path):
    """Yield (workflow, job, step, allowed list, denied list, label) for
    every agent step of one workflow file."""
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    wf = os.path.basename(path)
    for job_id, job in (doc.get("jobs") or {}).items():
        for i, step in enumerate((job or {}).get("steps") or []):
            step = step or {}
            name = step.get("name") or step.get("id") or f"#{i}"
            w = step.get("with") or {}
            if str(step.get("uses", "")).endswith("wing-commander-tool-args"):
                denied = (split(w.get("default-disallowed-tools"))
                          + split(w.get("always-deny-tools"))
                          + split(w.get("extra-disallowed-tools")))
                # A whole-input expression (`${{ inputs.x }}`) is an
                # adopter-supplied grant the gate cannot read; any entry that
                # names a tool (`Bash(...)`, even with an expression inside
                # it) or is written literally is checked like any other. The
                # override input replaces the defaults at run time, so its
                # literal entries are checked too.
                def readable(e):
                    return "${{" not in e or e.startswith("Bash")
                extra = [e for e in split(w.get("extra-allowed-tools"))
                         + split(w.get("allowed-tools-override"))
                         if readable(e)]
                allowed = [e for e in split(w.get("default-allowed-tools"))
                           + extra if e not in denied]
                yield wf, job_id, name, allowed, denied, str(
                    w.get("step-label", ""))
            args = w.get("claude_args")
            if isinstance(args, str) and "--allowedTools" in args:
                m = flag_value(args, "--allowedTools")
                d = flag_value(args, "--disallowedTools")
                denied = split(d)
                allowed = [e for e in split(m) if e not in denied]
                yield wf, job_id, name, allowed, denied, ""


def check_git(g):
    wf, job, step, allowed, denied, _label = g
    out = []
    for e in denied:
        if WRAPPER.match(e):
            out.append(f"(1 git) {wf} job {job!r} step {step!r}: deny {e!r} "
                       f"blocks the git_read.py wrapper, the only git "
                       f"log/diff/show form an agent may use; deny the raw "
                       f"git forms instead.")
    for e in allowed:
        where = f"{wf} job {job!r} step {step!r}: grant {e!r}"
        if e == "Bash" or GIT_BROAD.match(e) or GIT_RAW.match(e):
            out.append(f"(1 git) {where} -- git log/diff/show take "
                       f"--output=<path>; use the pristine git_read.py "
                       f"wrapper grant instead.")
        elif GIT_WRAPPER_LIKE.search(e) and not WRAPPER.match(e):
            out.append(f"(1 git) {where} -- a git_read.py path that is not "
                       f"the trusted copy.")
    return out


def check_act(g):
    wf, job, step, allowed, denied, label = g
    # The act step's label is "pr-conversation.act".
    if wf != "pr-conversation.yml" or label != "pr-conversation.act":
        return []
    out = []
    for e in allowed:
        p = bash_prefix(e)
        where = f"{wf} job {job!r} step {step!r}: grant {e!r}"
        if e == "Bash" or p == "gh":
            out.append(f"(2 act) {where} -- bare gh/Bash reaches every "
                       f"issue and label write.")
        elif under(p, LABEL_WRITES + PR_LABEL_WRITES):
            out.append(f"(2 act) {where} -- an act route files and labels "
                       f"through the deterministic post-agent step.")
        elif p == PR_CREATE and not all(d in denied for d in PR_CREATE_DENIES):
            out.append(f"(2 act) {where} -- gh pr create without the label "
                       f"denies {', '.join(PR_CREATE_DENIES)}.")
    return out


def check_spec_request(g):
    wf, job, step, allowed, _denied, _label = g
    out = []
    for e in allowed:
        p = bash_prefix(e)
        if e == "Bash" or p == "gh" or under(p, LABEL_WRITES):
            out.append(f"(3 spec-request) {wf} job {job!r} step {step!r}: "
                       f"grant {e!r} can put spec-request on an issue; only "
                       f"a deterministic step and the owner apply it.")
    return out


FILE_ISSUE = "wing-commander-act-file-issue"


def check_filing_labels(path):
    """Check 5: a deterministic filing step never applies spec-request."""
    doc = yaml.safe_load(open(path, encoding="utf-8")) or {}
    wf = os.path.basename(path)
    out = []
    for job_id, job in (doc.get("jobs") or {}).items():
        for i, step in enumerate((job or {}).get("steps") or []):
            step = step or {}
            if not str(step.get("uses", "")).endswith(FILE_ISSUE):
                continue
            label = str((step.get("with") or {}).get("label", "")).strip()
            if label == "spec-request":
                name = step.get("name") or step.get("id") or f"#{i}"
                out.append(f"(5 filing label) {wf} job {job_id!r} step "
                           f"{name!r}: files with label spec-request; a "
                           f"new-spec spin-off is a spec-proposal -- only "
                           f"the owner applies spec-request.")
    return out


def run_workflows(paths):
    out = []
    for path in paths:
        for g in grants(path):
            out += check_git(g) + check_act(g) + check_spec_request(g)
        out += check_filing_labels(path)
    return out


def check_root_denies(action_path):
    """Check 4: render the action's compose step for a root lifecycle."""
    doc = yaml.safe_load(open(action_path, encoding="utf-8"))
    script = ""
    for step in (doc.get("runs") or {}).get("steps") or []:
        if (step or {}).get("name") == COMPOSE_STEP:
            script = step.get("run") or ""
    if not script:
        return [f"(4 root) {action_path}: no step named {COMPOSE_STEP!r}."]
    bash = resolve_bash()
    out = []
    for nwp in ("", ".claude/", "specs/", ".git/,.wing-commander-pipeline/"):
        tmp = tempfile.mkdtemp(prefix="wc-agent-grant-")
        try:
            env = {"STEP_LABEL": "gate-agent-grant", "DEFAULT_ALLOWED": "Read",
                   "DEFAULT_DISALLOWED": "WebFetch", "EXTRA_ALLOWED": "",
                   "EXTRA_DISALLOWED": "", "ALLOWED_OVERRIDE": "__unset__",
                   "DISALLOWED_OVERRIDE": "__unset__", "NO_WRITE_PATHS": nwp,
                   "PROJECT": "", "PROJECT_DENY": "", "ALWAYS_DENY": "",
                   "GITHUB_ACTION_PATH": os.path.dirname(
                       os.path.abspath(action_path))}
            rc, text, outputs, _ = run_step(
                bash, script, tmp, env, tmp,
                shell=step_shell(action_path, COMPOSE_STEP))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0:
            out.append(f"(4 root) compose step exited {rc} for "
                       f"no-write-paths={nwp!r}: {text.strip()[:200]}")
            continue
        denied = outputs.get("disallowed-tools", "").split(",")
        for p in PROTECTED_PATHS:
            for tool in ("Edit", "Write"):
                want = f"{tool}({p}**)"
                n = denied.count(want)
                if n != 1:
                    out.append(f"(4 root) root lifecycle with no-write-paths="
                               f"{nwp!r}: {want} appears {n} times in "
                               f"disallowed-tools, expected exactly once.")
    return out


def run_fixture(path):
    action = os.path.join(path, "action.yml")
    if os.path.exists(action):
        return check_root_denies(action)
    return run_workflows(sorted(glob.glob(os.path.join(path, "*.yml"))))


def run_fixtures():
    failures = []
    dirs = sorted(d for d in glob.glob(os.path.join(FIXTURES, "*"))
                  if os.path.isdir(d))
    if not dirs:
        return [f"no fixtures under {FIXTURES}"]
    for d in dirs:
        name = os.path.basename(d)
        found = run_fixture(d)
        if name.startswith("pass-"):
            if found:
                failures.append(f"fixture {name} should pass, got: {found}")
        elif not found:
            failures.append(f"fixture {name} should fail the gate and "
                            f"passed -- the gate cannot fail its subject.")
    return failures


def check_git_raw_regex():
    """GIT_RAW finds log/diff/show behind global options and stays linear
    on a long run of dashes (no catastrophic backtracking)."""
    import time
    failures = []
    for entry, want in (("Bash(git log:*)", True),
                        ("Bash(git --no-pager log:*)", True),
                        ("Bash(git --no-pager -p diff:*)", True),
                        ("Bash(git -C . diff:*)", True),
                        ("Bash(git -c k=v log:*)", True),
                        ("Bash(git --git-dir=.git show:*)", True),
                        ("Bash(git status:*)", False)):
        if bool(GIT_RAW.match(entry)) != want:
            failures.append(f"GIT_RAW on {entry!r}: expected {want}")
    hostile = "Bash(git -" + "-- -" * 5000 + "!"
    start = time.monotonic()
    GIT_RAW.match(hostile)
    if time.monotonic() - start > 1.0:
        failures.append("GIT_RAW backtracks on a long run of dashes")
    return failures


def main():
    args = sys.argv[1:]
    if args and args[0] in ("--fixtures", "--self-test"):
        failures = run_fixtures() + check_git_raw_regex()
        what = "fixtures"
    else:
        failures = (run_workflows(sorted(glob.glob(
            os.path.join(WORKFLOWS, "*.yml")))) + check_root_denies(TOOL_ARGS)
            + run_fixtures() + check_git_raw_regex())
        what = "the shipped workflows and fixtures"
    for f in failures:
        print(f"::error::{f}")
    if failures:
        print(f"verify-agent-grant-write-boundary: {len(failures)} "
              f"failure(s) in {what}.")
        return 1
    print(f"verify-agent-grant-write-boundary: ok ({what}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Gate: pipeline-checkout containment under a project working directory
(spec 114 FR-025).

A job that runs its agent from a project folder P resolves every relative
path against P, so a read-only grant naming `.wing-commander-pipeline/...`
or a repository tooling script (`.github/scripts/...`) would point inside P
instead of at the workspace-root checkout. Such grants must be absolute
(`${GITHUB_WORKSPACE}/...` or `${{ github.workspace }}/...`).

Checks:
  * fixtures/project-checkout-containment/cases.json: the grant rule accepts
    absolute grants and refuses relative ones in a project-wired job, and
    leaves an unwired (root) job alone;
  * wing-commander-tool-args, the one home for grants (research D10): for a
    project it composes, beside each relative `.wing-commander-pipeline/` or
    `.github/scripts/` Bash grant, its twin absolute under GITHUB_WORKSPACE,
    and for the root it composes nothing new (fixtures `tool_args`);
  * a deny written for `git push`, from any input, denies git_push.py too;
  * a caller's list naming git_read.py through python3 covers it by path too;
  * the real workflows: in every job that uses wing-commander-project, every
    tool-args call passes the project and its default grants compose those
    twins. The agent itself still starts at the workspace root (research D9:
    the Spec Kit project-root override, not a working directory), so the
    relative grant stays valid beside its twin;
  * the branch-tracking refusal (P/.wing-commander-pipeline/x) is owned by
    verify-pipeline-checkout-guard.py's nested-branch scenario; this gate
    asserts the guard script still pathspecs it at any depth.

Exit 0 when everything behaves; 1 otherwise.
"""
import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL_ARGS = os.path.join(ROOT, ".github", "actions", "wing-commander-tool-args", "action.yml")
CASES = os.path.join(ROOT, ".github", "scripts", "fixtures", "project-checkout-containment", "cases.json")
GUARD = os.path.join(ROOT, ".github", "scripts", "pipeline-checkout-guard.sh")

# A grant token naming a path that must resolve at the workspace root.
ROOTED = re.compile(r"(?<![\w/.}])(\.wing-commander-pipeline/|\.github/scripts/)")
ABSOLUTE = re.compile(r"(\$\{GITHUB_WORKSPACE\}|\$\{\{\s*github\.workspace\s*\}\})/$")


def relative_rooted_paths(grant):
    """-> the rooted path prefixes in grant that are not workspace-absolute."""
    bad = []
    for m in ROOTED.finditer(grant):
        before = grant[: m.start()]
        # `.wing-commander-pipeline/.github/scripts/` is one path: judge it
        # by what precedes the outer prefix only.
        if before.endswith(".wing-commander-pipeline/"):
            continue
        if not ABSOLUTE.search(before):
            bad.append(m.group(1))
    return bad


def check_case(case):
    if not case["project_wired"]:
        return []
    return relative_rooted_paths(case["grant"])


WS = "/gate-ws"


def compose_text(default_allowed, project, output="allowed-tools", **inputs):
    """-> one tool list (`output`) wing-commander-tool-args composes, as text (D10's one home)."""
    with open(TOOL_ARGS, encoding="utf-8") as fh:
        step = yaml.safe_load(fh)["runs"]["steps"][0]
    script = step["run"]
    # The step's own constants (env values with no expression), as the
    # runner sets them.
    constants = {k: str(v) for k, v in (step.get("env") or {}).items() if "${{" not in str(v)}
    with tempfile.TemporaryDirectory() as tmp:
        out, summary = os.path.join(tmp, "out"), os.path.join(tmp, "summary")
        for p in (out, summary):
            open(p, "w", encoding="utf-8").close()
        env = {**os.environ, **constants, "STEP_LABEL": "gate-161", "DEFAULT_ALLOWED": default_allowed,
               "DEFAULT_DISALLOWED": "", "EXTRA_ALLOWED": "", "EXTRA_DISALLOWED": "",
               "ALLOWED_OVERRIDE": "__unset__", "DISALLOWED_OVERRIDE": "__unset__",
               "NO_WRITE_PATHS": "", "PROJECT": project, "GITHUB_WORKSPACE": WS,
               "GITHUB_OUTPUT": out, "GITHUB_STEP_SUMMARY": summary,
               "GITHUB_ACTION_PATH": os.path.dirname(TOOL_ARGS), **inputs}
        r = subprocess.run(["bash", "-eo", "pipefail", "-c", script], capture_output=True, text=True, env=env, check=False)
        with open(out, encoding="utf-8") as fh:
            m = re.search(rf"^{output}=(.*)$", fh.read(), re.M)
    if r.returncode != 0 or not m:
        raise RuntimeError(f"tool-args failed: {r.stderr!r}")
    return m.group(1)


def compose(*args, **inputs):
    """-> compose_text's list, split at its commas."""
    return compose_text(*args, **inputs).split(",")


def missing_twins(default_allowed, project):
    """Rooted relative Bash grants whose workspace-absolute twin is not composed."""
    composed = compose(default_allowed, project)
    missing = []
    for grant in composed:
        if not grant.startswith("Bash(") or not relative_rooted_paths(grant):
            continue
        twin = re.sub(r"(?<![\w/.}])(\.wing-commander-pipeline/|\.github/scripts/)", WS + r"/\1", grant)
        if twin not in composed:
            missing.append(grant)
    return missing, composed


def check_tool_args(data, errors):
    """The composite adds the twins for a project and nothing for the root."""
    for name, case in data.get("tool_args", {}).items():
        missing, composed = missing_twins(case["default_allowed"], case["project"])
        if case["project"] and missing:
            errors.append(f"tool_args {name}: no workspace-absolute twin for {missing}")
        if not case["project"] and composed != case["default_allowed"].split(","):
            errors.append(f"tool_args {name}: the root composition changed: {composed!r}")


def check_edit_scope(errors):
    """`Edit(./**)` names the checkout absolutely, from any input; a narrower
    path is left as written."""
    rule = f"Edit(/{WS}/**)"
    for label, project, inputs in (
            ("the defaults", "", {}), ("the defaults, for a project", "ideas/alpha", {}),
            ("extra-allowed-tools", "", {"EXTRA_ALLOWED": "Edit(./**)"}),
            ("allowed-tools-override", "", {"ALLOWED_OVERRIDE": "Edit(./**),Edit(./docs/**)"})):
        got = [e for e in compose("Read,Edit(./**),Edit(./docs/**)", project, **inputs) if e.startswith("Edit(")]
        if got != [rule, "Edit(./docs/**)"]:
            errors.append(f"tool_args {label}: the file grant is {got}, expected {rule} and Edit(./docs/**)")
    # A folder reached through a symlink (a self-hosted runner's work folder)
    # also gets its rules by the resolved path, or every edit is refused.
    with tempfile.TemporaryDirectory() as tmp:
        tmp = os.path.realpath(tmp)
        os.mkdir(os.path.join(tmp, "real"))
        link = os.path.join(tmp, "link")
        try:
            os.symlink(os.path.join(tmp, "real"), link)
        except OSError:
            return  # no symlink right on this machine (Windows)
        got = compose(f"Read,Edit(./**),Edit(/{link}/body.md),Edit(/{tmp}/real/x.md)", "", GITHUB_WORKSPACE=link)
    want = ["Read", f"Edit(/{link}/**)", f"Edit(/{tmp}/real/**)", f"Edit(/{link}/body.md)",
            f"Edit(/{tmp}/real/body.md)", f"Edit(/{tmp}/real/x.md)"]
    if got != want:
        errors.append(f"tool_args through a symlink: composed {got}, expected {want}")


def check_push_deny(errors):
    """A deny a `git push` can match also denies git_push.py, the script an
    agent pushes with, whatever form the script is granted in."""
    form = "Bash({}.wing-commander-pipeline/.github/scripts/git_push.py{})"
    script = form.format("", ":*")
    path = "*.wing-commander-pipeline/.github/scripts/git_push.py"
    full = [f"Bash({path}*)"]
    whole = full + [script]
    twins = whole + [form.format(WS + "/", ":*")]

    def narrowed(*tails):
        return [f"Bash({path}{t})" for t in tails]

    for deny, want in (
            ("Bash(git push:*)", whole), ("Bash(git push *)", whole), ("Bash(git push*)", whole),
            ("Bash(git:*)", whole), ("Bash(git *)", whole), ("Bash(git p*)", whole),
            ("Bash(*git push*)", whole), ("Bash(*git *)", whole), ("Bash(*push*)", whole),
            ("Bash(git push)", narrowed("")),
            ("Bash(git push origin main)", narrowed(" origin main")),
            ("Bash(git push origin main:*)", narrowed(" origin main", " origin main *")),
            ("Bash(git * main)", narrowed("* main")),
            ("Bash(git * main:*)", narrowed("* main", "* main *")),
            ("Bash(git p* origin main*)", narrowed("* origin main*")),
            ("Bash(*push origin main*)", narrowed(" origin main*")),
            # No push matches these, or they reach the script as written.
            ("Bash(git pull:*),Bash(git stash push:*),Bash(git add:*)", []),
            ("Bash(python3 x:*),Bash(g:*),Bash(*main*),Bash(git -C *)", [])):
        got = [e for e in compose("Read," + script, "", "disallowed-tools", EXTRA_DISALLOWED=deny)
               if "git_push.py" in e]
        if sorted(got) != sorted(want):
            errors.append(f"tool_args deny {deny}: script denies {got}, expected {want}")

    deny = "Bash(git push:*)"
    for label, project, inputs, want in (
            ("project-deny-tools", "ideas/alpha", {"PROJECT_DENY": deny}, twins),
            ("project-deny-tools over an extra-allowed script", "ideas/alpha",
             {"PROJECT_DENY": deny, "EXTRA_ALLOWED": script}, twins),
            ("root project-deny-tools", "", {"PROJECT_DENY": deny}, []),
            ("disallowed-tools-override", "", {"DISALLOWED_OVERRIDE": deny}, whole),
            ("always-deny-tools", "", {"ALWAYS_DENY": deny}, whole),
            ("a narrowed script grant", "",
             {"ALLOWED_OVERRIDE": form.format("", " origin:*"), "EXTRA_DISALLOWED": deny},
             full + [form.format("", " origin:*")]),
            ("a grant that does not name the script", "",
             {"ALLOWED_OVERRIDE": "Bash(python3 .wing-commander-pipeline/.github/scripts/*)",
              "EXTRA_DISALLOWED": deny}, full),
            ("a grant of every command", "", {"ALLOWED_OVERRIDE": "Bash", "EXTRA_DISALLOWED": deny}, full)):
        got = [e for e in compose("Read," + script, project, "disallowed-tools", **inputs) if "git_push.py" in e]
        if sorted(got) != sorted(want):
            errors.append(f"tool_args {label} {inputs}: script denies {got}, expected {want}")
    # Matched as Claude Code does, `*` standing for any text: running
    # the script is denied, and a command that only names the file is not.
    denies = [e[len("Bash("):-1] for e in compose(script, "", "disallowed-tools", EXTRA_DISALLOWED=deny)
              if e.startswith("Bash(*")]
    run = form.format("", "")[len("Bash("):-1]
    for command, want in (
            (run, True), (run + " origin HEAD", True), (f"{WS}/{run}", True), (f"python3 -I {run}", True),
            (".wing-commander-pipeline/.github/scripts/git_read.py log -- .github/scripts/git_push.py", False),
            ('git commit -m "python: reword git_push.py"', False)):
        if any(fnmatch.fnmatchcase(command, d) for d in denies) != want:
            errors.append(f"tool_args deny {deny}: `{command}` should {'' if want else 'not '}be denied by {denies}")
    statement = ",".join(compose("Bash(cat:*)," + script, "", "shell-commands", EXTRA_DISALLOWED=deny))
    if "git_push.py" in statement or "`cat`" not in statement:
        errors.append(f"tool_args: the statement claims a denied push: {statement}")


def check_old_read_form(errors):
    """A caller's list written when git_read.py was granted through python3
    still allows, or denies, the script by the path agents are told to run."""
    new = "Bash(.wing-commander-pipeline/.github/scripts/git_read.py:*)"
    old = new.replace("Bash(", "Bash(python3 -I ")
    log = new.replace(":*", " log:*")
    for label, output, inputs, want in (
            ("allowed-tools-override", "allowed-tools", {"ALLOWED_OVERRIDE": f"Read,{old}"}, ["Read", old, new]),
            ("extra-allowed-tools", "allowed-tools", {"EXTRA_ALLOWED": log.replace("Bash(", "Bash(python3 -I ")},
             ["Read", log.replace("Bash(", "Bash(python3 -I "), log]),
            ("allowed-tools-override in the new form", "allowed-tools", {"ALLOWED_OVERRIDE": f"Read,{new}"}, ["Read", new]),
            ("extra-disallowed-tools", "disallowed-tools", {"EXTRA_DISALLOWED": old}, [old, new]),
            ("disallowed-tools-override", "disallowed-tools", {"DISALLOWED_OVERRIDE": old}, [old, new]),
            ("always-deny-tools", "disallowed-tools", {"EXTRA_ALLOWED": old, "ALWAYS_DENY": old}, [old, new]),
            ("default-disallowed-tools", "disallowed-tools", {"DEFAULT_DISALLOWED": f"WebFetch,{old}"}, [old, new]),
            ("project-deny-tools", "disallowed-tools", {"PROJECT": "ideas/alpha", "PROJECT_DENY": old}, [old, new]),
            # A folded YAML value ends in a newline.
            ("allowed-tools-override with a final newline", "allowed-tools", {"ALLOWED_OVERRIDE": f"Read,{old}\n"},
             ["Read", old, new]),
            ("extra-disallowed-tools with a final newline", "disallowed-tools", {"EXTRA_DISALLOWED": f"{old}\n"},
             [old, new]),
            ("always-deny-tools with a final newline", "disallowed-tools", {"ALWAYS_DENY": f"{old}\n"}, [old, new]),
            # The caller's own deny by path outlasts an allow in the old form.
            ("allowed-tools-override against a deny by path", "disallowed-tools",
             {"ALLOWED_OVERRIDE": f"Read,{old}", "EXTRA_DISALLOWED": f"WebFetch, {new}"}, [new]),
            ("extra-allowed-tools against a deny by path", "disallowed-tools",
             {"EXTRA_ALLOWED": old, "DISALLOWED_OVERRIDE": new}, [new]),
            # An entry both allowed and denied stays allowed, in both forms.
            ("the same entry allowed and denied", "disallowed-tools", {"EXTRA_ALLOWED": old, "EXTRA_DISALLOWED": old}, [])):
        got = [e for e in compose("Read", "", output, **inputs) if e == "Read" or "git_read.py" in e]
        # The new form is appended as a copy of the list, so entries repeat.
        if set(got) != set(want):
            errors.append(f"tool_args {label} with git_read.py's old form: composed {got}, expected {want}")

    # The carry-over adds to the list and changes nothing in it: an entry
    # holding a comma stays whole, and so do the entries after it.
    old_comma, new_comma = (e.replace(":*", " log --format=%h,%s:*") for e in (old, new))
    for name, output, project in (("ALLOWED_OVERRIDE", "allowed-tools", ""), ("EXTRA_ALLOWED", "allowed-tools", ""),
                                  ("DEFAULT_DISALLOWED", "disallowed-tools", ""), ("EXTRA_DISALLOWED", "disallowed-tools", ""),
                                  ("DISALLOWED_OVERRIDE", "disallowed-tools", ""), ("ALWAYS_DENY", "disallowed-tools", ""),
                                  ("PROJECT_DENY", "disallowed-tools", "ideas/alpha")):
        got = compose_text("Read", project, output, **{name: f"{old_comma},Edit(docs/**)"})
        if f"{old_comma},Edit(docs/**)" not in got or f"{new_comma},Edit(docs/**)" not in got:
            errors.append(f"tool_args {name}: an entry holding a comma did not stay whole beside its by-path form: {got}")
    # Two lists whose entries share a piece after a comma both stay whole.
    kept = "Bash(b x,y),Bash(z:*)"
    got = compose_text("Read", "ideas/alpha", "disallowed-tools", DEFAULT_DISALLOWED="Bash(a x,y)", PROJECT_DENY=kept)
    if kept not in got:
        errors.append(f"tool_args: composing the finished list again broke {kept}: {got}")


def check_workflows(errors):
    """Every project-wired job's tool-args call composes the absolute twins."""
    wf_dir = os.path.join(ROOT, ".github", "workflows")
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            steps = (job or {}).get("steps") or []
            if not any("wing-commander-project" in str(s.get("uses", "")) for s in steps if isinstance(s, dict)):
                continue
            for s in steps:
                if not isinstance(s, dict) or "wing-commander-tool-args" not in str(s.get("uses", "")):
                    continue
                w = s.get("with") or {}
                if "project" not in w:
                    errors.append(f"{fn}:{job_name}: tool-args step {s.get('name')!r} in a project-wired job passes no project")
                    continue
                val = w.get("default-allowed-tools")
                if isinstance(val, str):
                    missing, _ = missing_twins(val, "ideas/alpha")
                    for grant in missing:
                        errors.append(f"{fn}:{job_name}: {grant!r} composes no workspace-absolute twin for a project")


def check_guard_script(errors):
    with open(GUARD, encoding="utf-8") as fh:
        text = fh.read()
    if ':(glob)**/$PIPE' not in text:
        errors.append("pipeline-checkout-guard.sh no longer refuses a nested tracked .wing-commander-pipeline/")


def main():
    with open(CASES, encoding="utf-8") as fh:
        data = json.load(fh)
    errors = []
    for name, case in data["grants"].items():
        bad = check_case(case)
        if case["expect"] == "pass" and bad:
            errors.append(f"grant {name}: expected pass, got relative {bad}")
        if case["expect"] == "fail" and not bad:
            errors.append(f"grant {name}: expected refusal, passed")
    check_tool_args(data, errors)
    check_edit_scope(errors)
    check_push_deny(errors)
    check_old_read_form(errors)
    check_workflows(errors)
    check_guard_script(errors)
    if errors:
        print("verify-pipeline-checkout-containment: FAIL")
        for e in errors:
            print("  " + e)
        return 1
    print("verify-pipeline-checkout-containment: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())

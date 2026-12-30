#!/usr/bin/env python3
"""Gate: subfolder containment (spec 114 FR-021, FR-022).

Runs the real shell of two composites against fixtures/project-containment/
cases.json:
  * wing-commander-tool-args -- the project-aware .claude/ and .git/ denies,
    which must hold even when no-write-paths is overridden by the caller;
  * wing-commander-containment -- fails on any change outside the project
    folder, passes for changes (moves, child-index edits) inside it.
  * _shared/containment.sh pre-push -- the hook an agent that pushes itself
    (pr-conversation's act leg) runs: refuses a push carrying a change
    outside the folder, allows one inside it and a branch deletion.
  * wing-commander-publish-stranded-commits -- the !cancelled() rescue after
    the containment check: publishes nothing when the unpushed commits touch
    a path outside the folder, and is handed the job's project wherever a
    containment check runs.
  * rebase.yml's conflict manifest and "Verify AI resolution scope" -- a
    real conflict on a non-ASCII name inside the folder survives the
    composite's filter mode and passes the scope check (T068).
It also checks that every workflow step running claude-code-action in a
workflow that composes tool-args consumes the composed allowed-tools output,
and that every Edit/Write agent in a project-wired job has a containment
guard (the composite, or a step calling _shared/containment.sh).

Exit 0 when every case behaves; 1 otherwise.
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
from wc_push_grant import PUSH_GRANT_RE  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ACTIONS = os.path.join(ROOT, ".github", "actions")
CASES = os.path.join(ROOT, ".github", "scripts", "fixtures", "project-containment", "cases.json")


def action_script(name):
    with open(os.path.join(ACTIONS, name, "action.yml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return doc["runs"]["steps"][0]["run"]


def run_script(script, env, cwd, name):
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "output")
        summary = os.path.join(tmp, "summary")
        for p in (out, summary):
            open(p, "w", encoding="utf-8").close()
        full = dict(os.environ)
        full.update(env)
        full.update(
            GITHUB_OUTPUT=out,
            GITHUB_STEP_SUMMARY=summary,
            GITHUB_ACTION_PATH=os.path.join(ACTIONS, name),
        )
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, cwd=cwd, env=full, check=False)
        with open(out, encoding="utf-8") as fh:
            return r, fh.read()


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def tool_args_env():
    with open(os.path.join(ACTIONS, "wing-commander-tool-args", "action.yml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh)["runs"]["steps"][0]["env"]


def tool_args(case, script):
    env = {
        "STEP_LABEL": "fixture",
        "DEFAULT_ALLOWED": case.get("default_allowed", "Read,Edit,Write"),
        "DEFAULT_DISALLOWED": "",
        "EXTRA_DISALLOWED": "",
        "ALLOWED_OVERRIDE": "__unset__",
        "DISALLOWED_OVERRIDE": case.get("disallowed_override", "__unset__"),
        "NO_WRITE_PATHS": case.get("no_write_paths", ""),
        "PROJECT": case["project"],
        "PROJECT_DENY": case.get("project_deny_tools", ""),
        # The step's own constant, read from action.yml as the runner sets it.
        "HOOK_BYPASS_DENIES": tool_args_env()["HOOK_BYPASS_DENIES"],
        "PROJECT_API_DENY": tool_args_env()["PROJECT_API_DENY"],
        "EXTRA_ALLOWED": case.get("extra_allowed", ""),
    }
    r, out = run_script(script, env, ROOT, "wing-commander-tool-args")
    if r.returncode != 0:
        return None, None, r.stderr
    m = re.search(r"^disallowed-tools=(.*)$", out, re.M)
    a = re.search(r"^allowed-tools=(.*)$", out, re.M)
    s = re.search(r"^shell-commands=(.*)$", out, re.M)
    if s and any(f"`{c}`" in s.group(1) for c in case.get("not_stated", [])):
        return None, None, f"the tooling statement still names one of {case['not_stated']!r}: {s.group(1)!r}"
    return (m.group(1) if m else ""), (a.group(1) if a else ""), ""


def contain(case, script):
    with tempfile.TemporaryDirectory() as top:
        origin = os.path.join(top, "origin.git")
        tmp = os.path.join(top, "work")
        os.makedirs(tmp)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True, capture_output=True)
        git(tmp, "init", "-q", "-b", "main")
        git(tmp, "config", "user.email", "g@example.invalid")
        git(tmp, "config", "user.name", "gate")
        for rel in case["base_files"]:
            path = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("x\n")
        git(tmp, "add", "-A")
        git(tmp, "commit", "-q", "-m", "base")
        # The remote's main is the default branch the merge-base leg diffs
        # from (read with ls-remote, never origin/main).
        git(tmp, "remote", "add", "origin", origin)
        git(tmp, "push", "-q", "origin", "main")
        if case.get("remote_branch"):
            # Content already on another remote branch, outside P: it must
            # still be flagged when it arrives through a merge.
            git(tmp, "checkout", "-q", "-b", "other")
            for rel in case["remote_branch"]:
                with open(os.path.join(tmp, rel), "a", encoding="utf-8") as fh:
                    fh.write("o\n")
            git(tmp, "commit", "-q", "-am", "other")
            git(tmp, "push", "-q", "origin", "other")
            git(tmp, "checkout", "-q", "main")
            git(tmp, "merge", "-q", "--no-ff", "-m", "merge other", "other")
        if case.get("suffix_collision"):
            # MF-50: a remote branch whose name ends in /refs/heads/main also
            # matches `git ls-remote origin refs/heads/main`.
            git(tmp, "push", "-q", "origin", "HEAD:refs/heads/x/refs/heads/main")
        if case.get("forged_tracking_ref"):
            # The agent points origin/main at its own tip: the check must
            # still diff from the tip the remote reports.
            git(tmp, "update-ref", "refs/remotes/origin/main", "HEAD")
        if case.get("no_remote"):
            git(tmp, "remote", "remove", "origin")
        if case.get("earlier_run"):
            # A commit an earlier (restarted) run already made on the branch:
            # it precedes base-sha, so only the merge-base leg sees it.
            for rel in case["earlier_run"]:
                path = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write("r\n")
            git(tmp, "add", "-A")
            git(tmp, "commit", "-q", "-m", "earlier run")
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp, capture_output=True, text=True, check=True).stdout.strip()
        if case.get("bulk_remote_branches"):
            # #889: many branches the remote already carried before the
            # agent, each at its own commit, so each is its own tip.
            tree = rev(tmp, base + "^{tree}")
            specs = []
            for i in range(case["bulk_remote_branches"]):
                sha = subprocess.run(["git", "commit-tree", tree, "-p", base, "-m", f"bulk {i}"], cwd=tmp,
                                     capture_output=True, text=True, check=True).stdout.strip()
                specs.append(f"{sha}:refs/heads/bulk/{i}")
            git(tmp, "push", "-q", "origin", *specs)
        helpers = ""
        if case.get("snapshot"):
            # MF-48: install-pre-push's helper copies and its pre-agent
            # snapshot of the remote's branch heads.
            helpers = os.path.join(top, "helpers")
            os.makedirs(helpers)
            for name in ("containment.sh", "project-name.sh", "git-push-hardening.sh"):
                with open(os.path.join(ACTIONS, "_shared", name), encoding="utf-8") as src, \
                        open(os.path.join(helpers, name), "w", encoding="utf-8") as dst:
                    dst.write(src.read())
            heads = subprocess.run(["git", "ls-remote", "origin", "refs/heads/*"], cwd=tmp,
                                   capture_output=True, text=True, check=True).stdout
            if not case.get("drop_snapshot"):
                with open(os.path.join(helpers, "remote-heads.before"), "w", encoding="utf-8") as fh:
                    fh.write(heads)
        for ref, files in case.get("agent_pushes", {}).items():
            # The agent commits on another branch and pushes it itself.
            git(tmp, "checkout", "-q", "-b", "agent-side", base)
            for rel in files:
                path = os.path.join(tmp, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write("p\n")
            git(tmp, "add", "-A")
            git(tmp, "commit", "-q", "-m", "agent push")
            git(tmp, "push", "-q", "origin", "HEAD:refs/heads/" + ref)
            git(tmp, "checkout", "-q", "main")
            git(tmp, "branch", "-q", "-D", "agent-side")
            if case.get("lose_pushed_tips"):
                # The pushed commit's object is then lost from this
                # checkout, while HEAD's reflog still names it.
                sha = rev(tmp, "refs/remotes/origin/" + ref)
                os.remove(os.path.join(tmp, ".git", "objects", sha[:2], sha[2:]))
        for ref, rel in case.get("agent_raw_pushes", {}).items():
            # A commit-tree commit no local ref or HEAD reflog reaches,
            # pushed by raw sha (through origin, or by URL so no
            # remote-tracking ref moves).
            idx = os.path.join(top, "raw-index")
            env = dict(os.environ, GIT_INDEX_FILE=idx)
            run = lambda *a: subprocess.run(["git", *a], cwd=tmp, env=env, check=True,  # noqa: E731
                                            capture_output=True, text=True).stdout.strip()
            run("read-tree", base)
            blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=tmp, input="raw\n",
                                  check=True, capture_output=True, text=True).stdout.strip()
            run("update-index", "--add", "--cacheinfo", f"100644,{blob},{rel}")
            sha = run("commit-tree", run("write-tree"), "-p", base, "-m", "raw")
            os.remove(idx)
            git(tmp, "push", "-q", origin if case.get("raw_push_by_url") else "origin", f"{sha}:refs/heads/{ref}")
        for ref, files in case.get("concurrent_pushes", {}).items():
            # Another lifecycle's run moves its own branch meanwhile, from a
            # clone this checkout never fetches.
            other = os.path.join(top, "other-" + ref.replace("/", "-"))
            subprocess.run(["git", "clone", "-q", origin, other], check=True, capture_output=True)
            git(other, "config", "user.email", "g@example.invalid")
            git(other, "config", "user.name", "other")
            for rel in files:
                path = os.path.join(other, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "a", encoding="utf-8") as fh:
                    fh.write("c\n")
            git(other, "add", "-A")
            git(other, "commit", "-q", "-m", "concurrent")
            git(other, "push", "-q", "origin", "HEAD:refs/heads/" + ref)
        if case.get("agent_fetch"):
            # MF-57: the agent then runs `git fetch origin`, which brings the
            # concurrent run's commits into this object store but writes only
            # refs/remotes/*.
            git(tmp, "fetch", "-q", "origin")
        for rel in case.get("modify", []):
            with open(os.path.join(tmp, rel), "a", encoding="utf-8") as fh:
                fh.write("y\n")
        for rel in case.get("create", []):
            path = os.path.join(tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("z\n")
        for src, dst in case.get("move", []):
            os.makedirs(os.path.dirname(os.path.join(tmp, dst)), exist_ok=True)
            git(tmp, "mv", src, dst)
        for src, dst in case.get("copy", []):
            os.makedirs(os.path.dirname(os.path.join(tmp, dst)), exist_ok=True)
            with open(os.path.join(tmp, src), encoding="utf-8") as fh:
                body = fh.read()
            with open(os.path.join(tmp, dst), "w", encoding="utf-8") as fh:
                fh.write(body)
        for rel in case.get("remove", []):
            os.remove(os.path.join(tmp, rel))
        for rel in case.get("nested_repo", []):
            # An untracked nested git repository, like the trusted checkout.
            path = os.path.join(tmp, rel)
            os.makedirs(path, exist_ok=True)
            git(path, "init", "-q")
            with open(os.path.join(path, "f.txt"), "w", encoding="utf-8") as fh:
                fh.write("n\n")
        for rel in case.get("force_add", []):
            # An ignored file the agent force-adds (base .gitignore "x").
            git(tmp, "add", "-f", "--", rel)
        if case.get("commit"):
            git(tmp, "add", "-A")
            git(tmp, "commit", "-q", "-m", "agent")
        env = {"PROJECT": case["project"], "BASE_SHA": case.get("base_sha", base), "DEFAULT_BRANCH": case.get("default_branch", "main"),
               "HELPERS_DIR": helpers}
        calls = os.path.join(top, "git-calls")
        if "max_ancestry_calls" in case:
            # A git on PATH that logs each subcommand before running the
            # real one, so the case can count the check's ancestry calls.
            shim_dir = os.path.join(top, "shim")
            os.makedirs(shim_dir)
            with open(os.path.join(shim_dir, "git"), "w", encoding="utf-8") as fh:
                fh.write(f"#!/bin/sh\nprintf '%s\\n' \"$1\" >> '{calls}'\nexec '{shutil.which('git')}' \"$@\"\n")
            os.chmod(os.path.join(shim_dir, "git"), 0o755)
            env["PATH"] = shim_dir + os.pathsep + os.environ.get("PATH", "")
        r, out = run_script(script, env, tmp, "wing-commander-containment")
        r.github_output = out
        r.git_calls = []
        if os.path.exists(calls):
            with open(calls, encoding="utf-8") as fh:
                r.git_calls = fh.read().split()
        return r


def check_wiring(errors):
    wf_dir = os.path.join(ROOT, ".github", "workflows")
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            text = fh.read()
        if "wing-commander-tool-args" not in text or "claude-code-action" not in text:
            continue
        doc = yaml.safe_load(text)
        for job_name, job in (doc.get("jobs") or {}).items():
            steps = job.get("steps") or []
            composes = any("wing-commander-tool-args" in str(s.get("uses", "")) for s in steps)
            if not composes:
                continue
            for s in steps:
                if "claude-code-action" not in str(s.get("uses", "")):
                    continue
                if "outputs.allowed-tools" not in json.dumps(s):
                    errors.append(f"{fn}:{job_name}: claude-code-action step {s.get('name')!r} does not consume tool-args")


def writes(tool_list):
    return any(t.strip().split("(")[0] in ("Edit", "Write") for t in tool_list.split(","))


# What a job may hold and still be unable to publish a file: its own token
# reads the repository, a comment or a label carries no tree, and the OIDC
# token only names the run.
CANNOT_PUBLISH = {("contents", "read"), ("issues", "read"), ("issues", "write"),
                  ("pull-requests", "read"), ("pull-requests", "write"), ("id-token", "write")}


def guarded_by_publisher(jobs, job_name):
    """True when the agent's job can push nothing itself and every job that
    publishes for it is guarded (spec 145): the job holds only permissions
    that publish no file (CANNOT_PUBLISH) and no App credential, and each job that needs it and calls
    wing-commander-publish-stranded-commits runs the containment check
    before that call. At least one such job must exist. The check then runs
    on a runner the agent never touched."""
    job = jobs[job_name]
    perms = job.get("permissions")
    if not isinstance(perms, dict) or not set(perms.items()) <= CANNOT_PUBLISH:
        return False
    text = json.dumps(job)
    if any(t in text for t in ("app-private-key", "wing-commander-context", "scoped-app-token", "create-github-app-token")):
        return False
    publishers = 0
    for other in jobs.values():
        needs = other.get("needs") or []
        if job_name not in ([needs] if isinstance(needs, str) else needs):
            continue
        checked = False
        for s in other.get("steps") or []:
            uses = str(s.get("uses", ""))
            if uses.endswith("/wing-commander-containment") and str((s.get("with") or {}).get("mode", "check")) == "check":
                checked = True
            if uses.endswith("/wing-commander-publish-stranded-commits"):
                publishers += 1
                if not checked:
                    return False
    return publishers > 0


def check_guard_coverage(errors, wf_dir=None):
    """FR-021: every Edit/Write agent in a project-wired job is followed by a
    containment guard -- the wing-commander-containment composite, or a run
    step that calls the test's single home, _shared/containment.sh (the
    pre-push hook an agent that pushes itself needs, or rebase's scope
    check). An agent job that can push nothing may leave the guard to the
    job that publishes for it (guarded_by_publisher). A job is project-wired when it resolves a project or hands one to
    wing-commander-tool-args."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            steps = job.get("steps") or []
            grants = {}
            wired = False
            for s in steps:
                uses = str(s.get("uses", ""))
                if uses.endswith("/wing-commander-project"):
                    wired = True
                if uses.endswith("/wing-commander-tool-args"):
                    w = s.get("with") or {}
                    if str(w.get("project", "")).strip():
                        wired = True
                    if s.get("id"):
                        grants[s["id"]] = str(w.get("default-allowed-tools", ""))
            if not wired:
                continue
            for i, s in enumerate(steps):
                if "claude-code-action" not in str(s.get("uses", "")):
                    continue
                ids = re.findall(r"steps\.([\w-]+)\.outputs\.allowed-tools", json.dumps(s))
                if not any(writes(grants.get(x, "")) for x in ids):
                    continue
                guarded = any(
                    str(t.get("uses", "")).endswith("/wing-commander-containment")
                    or "_shared/containment.sh" in str(t.get("run", ""))
                    for j, t in enumerate(steps)
                    if j != i
                )
                if not guarded and not guarded_by_publisher(doc["jobs"], job_name):
                    errors.append(f"{fn}:{job_name}: Edit/Write agent {s.get('name')!r} in a project-wired job has no containment guard (FR-021)")
                else:
                    covered += 1
                # MF-10: for an agent granted a push, the post-agent check
                # comes after a push it made itself, so a pre-push hook must
                # already be in place.
                if not any(PUSH_GRANT_RE.search(grants.get(x, "")) for x in ids):
                    continue
                hooked = any(
                    str(t.get("uses", "")).endswith("/wing-commander-containment")
                    and str((t.get("with") or {}).get("mode", "")) == "install-pre-push"
                    for t in steps[:i]
                )
                if not hooked:
                    errors.append(f"{fn}:{job_name}: Edit/Write agent {s.get('name')!r} in a project-wired job runs with no containment pre-push hook installed before it (FR-021)")
    return covered


GUIDANCE_SPLICE = re.compile(r"\S\$\{\{ steps\.[\w-]+\.outputs\.(?:prompt-paragraph|routing-notes) \}\}")
# The same paragraph handed over by the job that resolved the project
# (pr-conversation.yml's act-pre): that job's own step must read the output.
HANDED_SPLICE = re.compile(r"\S\$\{\{ steps\.leg\.outputs\.project-paragraph \}\}")


def hands_over_paragraph(jobs, job_name):
    """True when a job this one needs puts the project composite's own
    prompt-paragraph in the context the agent job loads."""
    needs = jobs[job_name].get("needs") or []
    for other in [needs] if isinstance(needs, str) else needs:
        for s in (jobs.get(other) or {}).get("steps") or []:
            env = s.get("env") or {}
            if (str(env.get("PROJECT_PARAGRAPH", "")) == "${{ steps.project.outputs.prompt-paragraph }}"
                    and '"project-paragraph": $paragraph' in str(s.get("run", ""))
                    and '--arg paragraph "$PROJECT_PARAGRAPH"' in str(s.get("run", ""))):
                return True
    return False


def check_prompt_guidance(errors, wf_dir=None):
    """FR-006 (MF-12): every Edit/Write agent in a project-wired job reads
    the project folder's own constitution, extension hooks and skills, so
    its prompt carries the deterministic project paragraph (the
    wing-commander-project `prompt-paragraph` output; intake's own
    `routing-notes`),
    spliced onto the end of a prompt line so a root prompt gains no line."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            steps = job.get("steps") or []
            grants, wired = {}, False
            for s in steps:
                uses = str(s.get("uses", ""))
                if uses.endswith("/wing-commander-project"):
                    wired = True
                if uses.endswith("/wing-commander-tool-args"):
                    w = s.get("with") or {}
                    wired = wired or bool(str(w.get("project", "")).strip())
                    if s.get("id"):
                        grants[s["id"]] = str(w.get("default-allowed-tools", ""))
            if not wired:
                continue
            for s in steps:
                if "claude-code-action" not in str(s.get("uses", "")):
                    continue
                ids = re.findall(r"steps\.([\w-]+)\.outputs\.allowed-tools", json.dumps(s))
                if not any(writes(grants.get(x, "")) for x in ids):
                    continue
                prompt = str((s.get("with") or {}).get("prompt", ""))
                if not GUIDANCE_SPLICE.search(prompt) and not (
                        HANDED_SPLICE.search(prompt) and hands_over_paragraph(doc["jobs"], job_name)):
                    errors.append(f"{fn}:{job_name}: Edit/Write agent {s.get('name')!r} in a project-wired job carries no project paragraph spliced onto a prompt line (FR-006)")
                else:
                    covered += 1
    return covered


def check_guidance_output(errors):
    """The paragraph itself: it names the folder's constitution, extension
    hooks and skills, and the root gets nothing."""
    with open(os.path.join(ACTIONS, "wing-commander-project", "action.yml"), encoding="utf-8") as fh:
        resolve = yaml.safe_load(fh)["runs"]["steps"][0]["run"]
    for identity, want in (("ideas/alpha/001-x", True), ("001-x", False)):
        env = {"GH_TOKEN": "", "ROUTING_PREFIX": "", "ISSUE": "", "IDENTITY": identity,
               "IDENTITY_KIND": "slug", "CHECK_FOLDER": "false", "FINDINGS_LABEL_PREFIX": ""}
        r, out = run_script(resolve, env, ROOT, "wing-commander-project")
        m = re.search(r"^prompt-paragraph<<(\w+)\n(.*?)\n\1$", out, re.M | re.S)
        text = m.group(2) if m else ""
        if r.returncode != 0:
            errors.append(f"guidance: resolve failed for {identity!r}: {r.stderr!r}")
        elif want:
            for path in ("ideas/alpha/.specify/memory/constitution.md", "ideas/alpha/.specify/extensions.yml",
                         "ideas/alpha/.claude/skills/<name>/SKILL.md"):
                if path not in text:
                    errors.append(f"guidance: the project paragraph does not name {path}")
            if not text.startswith("\n\n") or not text.endswith("\n"):
                errors.append("guidance: the project paragraph does not carry its own blank lines")
        elif m or "prompt-paragraph=\n" not in out:
            errors.append(f"guidance: the root gets a paragraph: {out!r}")


# Jobs whose last checkout is of the ref an earlier folder check already
# read: intake's agent works on the default branch the routing gate checked
# the folder on (with check-folder on), re-checked out only as the bot.
STALE_FOLDER_EXEMPT = {("intake.yml", "intake")}


def is_root_checkout(step):
    w = step.get("with") or {}
    return str(step.get("uses", "")).startswith("actions/checkout@") and w.get("path") in (None, "", ".", "./")


def is_folder_check(step):
    uses, w = str(step.get("uses", "")), step.get("with") or {}
    if uses.endswith("/wing-commander-project"):
        return str(w.get("check-folder", "true")) != "false"
    return uses.endswith("/wing-commander-preflight") and "outputs.project" in str(w.get("project", ""))


def check_stale_folder(errors, wf_dir=None):
    """T036 (MF-22): in a project-wired job, the recorded folder is
    re-checked on the ref the agent works from -- a folder check
    (wing-commander-project with check-folder on, or a project preflight)
    after the last root checkout before every Edit/Write agent."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            if (fn, job_name) in STALE_FOLDER_EXEMPT:
                continue
            steps = job.get("steps") or []
            grants, wired = {}, False
            for s in steps:
                uses = str(s.get("uses", ""))
                if uses.endswith("/wing-commander-project"):
                    wired = True
                if uses.endswith("/wing-commander-tool-args"):
                    w = s.get("with") or {}
                    wired = wired or bool(str(w.get("project", "")).strip())
                    if s.get("id"):
                        grants[s["id"]] = str(w.get("default-allowed-tools", ""))
            if not wired:
                continue
            for i, s in enumerate(steps):
                if "claude-code-action" not in str(s.get("uses", "")):
                    continue
                ids = re.findall(r"steps\.([\w-]+)\.outputs\.allowed-tools", json.dumps(s))
                if not any(writes(grants.get(x, "")) for x in ids):
                    continue
                last = max((j for j in range(i) if is_root_checkout(steps[j])), default=-1)
                if any(is_folder_check(t) for t in steps[last + 1:i]):
                    covered += 1
                else:
                    errors.append(f"{fn}:{job_name}: Edit/Write agent {s.get('name')!r} runs with no project-folder check after its last checkout (T036)")
    return covered


STALE = """\
jobs:
  stage:
    steps:
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - uses: actions/checkout@v5
      - id: tool-args
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-tool-args
        with:
          default-allowed-tools: "Read,Edit"
          project: ${{ steps.project.outputs.project }}
      - name: Agent
        uses: anthropics/claude-code-action@v1
        with:
          claude_args: --allowedTools "${{ steps.tool-args.outputs.allowed-tools }}"
"""


def check_preflight_project(errors, wf_dir=None):
    """FR-005 (MF-14): in a project-wired job (one that reads any
    `outputs.project`), every preflight that requires Spec Kit is handed the
    project, so a subfolder lifecycle is checked inside its folder rather
    than refused at a root that need not be a Spec Kit project."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            if "outputs.project" not in json.dumps(job):
                continue
            for s in job.get("steps") or []:
                w = s.get("with") or {}
                if not str(s.get("uses", "")).endswith("/wing-commander-preflight") or str(w.get("require-speckit", "")) != "true":
                    continue
                if "outputs.project" not in str(w.get("project", "")):
                    errors.append(f"{fn}:{job_name}: preflight {s.get('name')!r} requires Spec Kit but is not handed the project (FR-005)")
                else:
                    covered += 1
    return covered


UNPROJECTED_PREFLIGHT = """\
jobs:
  stage:
    steps:
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - name: Preflight
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-preflight
        with:
          require-speckit: "true"
      - run: echo "${{ steps.project.outputs.project }}"
"""


PRE_PUSH = os.path.join(ACTIONS, "_shared", "containment.sh")

UNGUARDED = """\
jobs:
  act:
    steps:
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - id: tool-args
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-tool-args
        with:
          default-allowed-tools: "Read,Write,Bash(git push:*)"
          project: ${{ steps.project.outputs.project }}
      - name: Agent
        uses: anthropics/claude-code-action@v1
        with:
          claude_args: --allowedTools "${{ steps.tool-args.outputs.allowed-tools }}"
"""


SPLIT_PUBLISH = """\
jobs:
  retry:
    permissions:
      contents: read
    steps:
      - id: tool-args
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-tool-args
        with:
          default-allowed-tools: "Read,Write"
          project: ${{ needs.build.outputs.project }}
      - name: Agent
        uses: anthropics/claude-code-action@v1
        with:
          claude_args: --allowedTools "${{ steps.tool-args.outputs.allowed-tools }}"
  publish:
    needs: [build, retry]
    steps:
      - uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
        with:
          project: ${{ needs.build.outputs.project }}
      - uses: ./.wing-commander-pipeline/.github/actions/wing-commander-publish-stranded-commits
"""

# (label, text replaced, replacement, must be flagged)
SPLIT_CASES = (
    ("guarded publisher", "", "", False),
    ("the publisher has no check", "/wing-commander-containment", "/wing-commander-other", True),
    ("the publisher's step only installs the hook", "        with:\n          project: ${{ needs.build.outputs.project }}\n      - uses: ./.wing-commander-pipeline/.github/actions/wing-commander-publish", "        with:\n          mode: install-pre-push\n      - uses: ./.wing-commander-pipeline/.github/actions/wing-commander-publish", True),
    ("the publisher does not wait for the agent", "needs: [build, retry]", "needs: [build]", True),
    ("the agent's token can also comment", "contents: read", "contents: read\n      issues: write\n      pull-requests: write", False),
    ("the agent's token can push", "contents: read", "contents: write", True),
    ("the agent's job mints an App token", "      - name: Agent\n", "      - uses: ./.wing-commander-pipeline/.github/actions/wing-commander-context\n      - name: Agent\n", True),
)


UNSCOPED_RESCUE = """\
jobs:
  stage:
    steps:
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - name: Check agent changes stay inside the project folder
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
        with:
          project: ${{ steps.project.outputs.project }}
      - name: Publish stranded commits (post-agent)
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-publish-stranded-commits
        with:
          before-sha: abc
"""


UNGATED_RESCUE = """\
jobs:
  stage:
    steps:
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - name: Check agent changes stay inside the project folder
        id: containment
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
        with:
          project: ${{ steps.project.outputs.project }}
      - name: Publish stranded commits (post-agent)
        if: "!cancelled()"
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-publish-stranded-commits
        with:
          project: ${{ steps.project.outputs.project }}
"""


def check_rescue_scope(errors, wf_dir=None):
    """FR-021: the stranded-commit rescue runs on !cancelled(), after the
    containment check, so in a project-wired job it must be handed the same
    project the job's containment check uses -- else it publishes exactly
    what that check failed."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            steps = job.get("steps") or []
            guards = {
                str((s.get("with") or {}).get("project", "")).strip()
                for s in steps
                if str(s.get("uses", "")).endswith("/wing-commander-containment")
            }
            wired = bool(guards) or any(str(s.get("uses", "")).endswith("/wing-commander-project") for s in steps)
            if not wired:
                continue
            last_check = None
            for s in steps:
                uses = str(s.get("uses", ""))
                if uses.endswith("/wing-commander-containment") and str((s.get("with") or {}).get("mode", "check")) == "check":
                    last_check = s
                    # MF-28: the caller hands over the default branch it
                    # resolved; the composite reads no event payload.
                    if not str((s.get("with") or {}).get("default-branch", "")).strip():
                        errors.append(f"{fn}:{job_name}: containment check {s.get('name')!r} is not handed the job's default branch (MF-28)")
                if not uses.endswith("/wing-commander-publish-stranded-commits"):
                    continue
                project = str((s.get("with") or {}).get("project", "")).strip()
                if not project or (guards and project not in guards):
                    errors.append(f"{fn}:{job_name}: {s.get('name')!r} is not handed the project its containment check uses (FR-021)")
                    continue
                # MF-36: the rescue runs on !cancelled(), so it must also be
                # gated on the check above it not having failed.
                if last_check is not None:
                    cid = last_check.get("id")
                    if not cid or f"steps.{cid}.outcome != 'failure'" not in str(s.get("if", "")):
                        errors.append(f"{fn}:{job_name}: {s.get('name')!r} is not gated on its containment check ({cid or 'no id'}) not having failed (FR-021, MF-36)")
                        continue
                covered += 1
    return covered


PIPELINE_DIR = ".wing-commander-pipeline"
FAILED_STEP_ACTION = "/wing-commander-failed-post-agent-step"
PROJECT_GATE = re.compile(r"(?:steps\.[\w-]+\.outputs|matrix)\.project != ''")


def _reads_pipeline(step):
    """A step that runs code from the pipeline checkout: a composite under
    it, or a run block that names it."""
    return str(step.get("uses", "")).startswith(f"./{PIPELINE_DIR}/") or f"{PIPELINE_DIR}/" in str(step.get("run", ""))


def _is_pipeline_removal(step):
    return str(step.get("run", "")).strip() == f"rm -rf -- {PIPELINE_DIR}"


def _is_pipeline_recheckout(step):
    w = step.get("with") or {}
    return (str(step.get("uses", "")).startswith("actions/checkout@")
            and str(w.get("path", "")) == PIPELINE_DIR
            and str(w.get("ref", "")).strip() == "${{ steps.pipeline-ref.outputs.ref }}")


def _runs_whenever_agent_ran(step, agent_id):
    """True when the step's `if:` admits every run in which the agent step
    ran: `always()`, optionally ANDed with the agent not having been
    skipped, and no other clause."""
    cond = str(step.get("if", "")).strip()
    clauses = [c.strip() for c in cond.split("&&")] if cond else []
    allowed = {"always()"} | ({f"steps.{agent_id}.outcome != 'skipped'"} if agent_id else set())
    return "always()" in clauses and set(clauses) <= allowed


def check_pipeline_recheckout(errors, wf_dir=None):
    """MF-46: the agent can write the pipeline checkout in the workspace
    (`git diff --output=<path>`), so in every subfolder-capable job (one
    with a containment check) each agent step is followed, before any step
    that runs code from that checkout, by `rm -rf -- .wing-commander-pipeline`
    and then a re-checkout at the job's pinned ref. Both run whenever the
    agent step ran, for a root lifecycle as well as a subfolder one: each
    `if:` is `always()`, optionally with `steps.<agent>.outcome != 'skipped'`,
    and nothing else -- in particular no project guard, since a root
    lifecycle runs the same composites, some holding WC_BOT_TOKEN or the
    App key. Subfolder-capable means the job uses wing-commander-containment
    in any mode.

    The same holds in every other job whose agent step is followed by a step
    that runs pipeline code (owner decision, 2026-11-27): the pair does not
    depend on the agent's grant staying narrow. An agent step in a job with
    no containment check and no pipeline step after it has nothing to
    replace, so it is skipped.

    A pair that can fail its job (neither step continue-on-error) is also
    named in the job's "Determine failed post-agent step" candidates-json,
    when the job has that step: otherwise the stalled notice cannot say
    which step stopped the stage."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            steps = job.get("steps") or []
            contained = any(str(s.get("uses", "")).endswith("/wing-commander-containment") for s in steps)
            for i, s in enumerate(steps):
                if "claude-code-action" not in str(s.get("uses", "")):
                    continue
                after = steps[i + 1:]
                first = next((j for j, t in enumerate(after) if _reads_pipeline(t)), len(after))
                if not contained and first == len(after):
                    continue
                rm = next((j for j, t in enumerate(after[:first]) if _is_pipeline_removal(t)), None)
                co = next((j for j, t in enumerate(after[:first]) if _is_pipeline_recheckout(t)), None)
                where = f"{fn}:{job_name}: agent {s.get('name')!r}"
                if rm is None or co is None or co < rm:
                    errors.append(f"{where} is not followed by `rm -rf -- {PIPELINE_DIR}` and a re-checkout at "
                                  f"steps.pipeline-ref.outputs.ref before the first step that runs pipeline code (MF-46)")
                    continue
                if not any(t.get("id") == "pipeline-ref" for t in steps[:i]):
                    errors.append(f"{where}: the job has no pipeline-ref step before the agent to re-checkout at (MF-46)")
                    continue
                if any(PROJECT_GATE.search(str(after[j].get("if", ""))) for j in (rm, co)):
                    errors.append(f"{where}: the pipeline removal/re-checkout is gated on a non-empty project, "
                                  f"so a root lifecycle runs pipeline code the agent could have written (MF-46)")
                    continue
                if not all(_runs_whenever_agent_ran(after[j], s.get("id")) for j in (rm, co)):
                    errors.append(f"{where}: the pipeline removal/re-checkout `if:` is not `always()` plus at most "
                                  f"`steps.{s.get('id')}.outcome != 'skipped'`, so it can skip after the agent ran (MF-46)")
                    continue
                lookup = next((t for t in steps if str(t.get("uses", "")).endswith(FAILED_STEP_ACTION)), None)
                if lookup is not None:
                    cands = str((lookup.get("with") or {}).get("candidates-json") or "")
                    unnamed = [after[j].get("name") for j in (rm, co)
                               if after[j].get("continue-on-error") is not True
                               and not (json.dumps(str(after[j].get("name"))) in cands
                                        and f"steps.{after[j].get('id')}.conclusion " in cands)]
                    if unnamed:
                        errors.append(f"{where}: the job's failed-post-agent-step candidates-json does not name "
                                      f"{', '.join(map(repr, unnamed))} with its .conclusion, so a stalled notice "
                                      f"cannot say the pipeline removal/re-checkout failed (MF-46)")
                        continue
                covered += 1
    return covered


def check_snapshot_freshness(errors, wf_dir=None):
    """MF-55: a check-mode containment step reading helpers-dir compares the
    remote's heads with that install-pre-push step's snapshot, so the
    snapshot must be taken after every agent step but the one being
    checked. Otherwise a branch moved before that agent ran (an earlier
    agent's push, the rescue push, another run's move) is charged to it."""
    wf_dir = wf_dir or os.path.join(ROOT, ".github", "workflows")
    covered = 0
    for fn in sorted(os.listdir(wf_dir)):
        if not fn.endswith(".yml"):
            continue
        with open(os.path.join(wf_dir, fn), encoding="utf-8") as fh:
            doc = yaml.safe_load(fh)
        for job_name, job in ((doc or {}).get("jobs") or {}).items():
            steps = job.get("steps") or []
            ids = {t.get("id"): j for j, t in enumerate(steps) if t.get("id")}
            for i, s in enumerate(steps):
                w = s.get("with") or {}
                if not str(s.get("uses", "")).endswith("/wing-commander-containment") or str(w.get("mode", "check")) != "check":
                    continue
                m = re.search(r"steps\.([\w-]+)\.outputs\.helpers-dir", str(w.get("helpers-dir", "")))
                if not m:
                    continue
                where = f"{fn}:{job_name}: containment check {s.get('name')!r}"
                j = ids.get(m.group(1))
                if j is None or j > i:
                    errors.append(f"{where} reads helpers-dir from {m.group(1)!r}, which is not an earlier step (MF-55)")
                    continue
                agents = sum("claude-code-action" in str(t.get("uses", "")) for t in steps[j + 1:i])
                if agents != 1:
                    errors.append(f"{where} compares with a snapshot taken {agents} agent steps before it, not directly before its own agent (MF-55)")
                    continue
                covered += 1
    return covered


STALE_SNAPSHOT = """\
jobs:
  stage:
    steps:
      - id: hook
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
        with:
          mode: install-pre-push
      - id: cycle
        uses: anthropics/claude-code-action@v1
      - id: retry
        uses: anthropics/claude-code-action@v1
      - name: Check agent changes stay inside the project folder (retry)
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
        with:
          helpers-dir: ${{ steps.hook.outputs.helpers-dir }}
"""


UNRECHECKED = """\
jobs:
  stage:
    steps:
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - name: Agent
        id: agent
        uses: anthropics/claude-code-action@v1
      - name: Remove the pipeline checkout (post-agent)
        if: always() && steps.agent.outcome != 'skipped'
        run: rm -rf -- .wing-commander-pipeline
      - name: Check agent changes stay inside the project folder
        id: containment
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
      - name: Re-checkout pipeline repository (post-agent)
        if: always() && steps.agent.outcome != 'skipped'
        uses: actions/checkout@v5
        with:
          ref: ${{ steps.pipeline-ref.outputs.ref }}
          path: .wing-commander-pipeline
"""


# The shape every subfolder-capable agent must have: `rm`, then a
# re-checkout at the pinned ref, both run whenever the agent ran. The
# mutations below are this text with one change each.
RECHECKED = """\
jobs:
  stage:
    steps:
      - id: pipeline-ref
        run: echo ref=x >> "$GITHUB_OUTPUT"
      - id: project
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-project
      - name: Agent
        id: agent
        uses: anthropics/claude-code-action@v1
      - name: Remove the pipeline checkout (post-agent)
        if: always() && steps.agent.outcome != 'skipped'
        run: rm -rf -- .wing-commander-pipeline
      - name: Re-checkout pipeline repository (post-agent)
        if: always() && steps.agent.outcome != 'skipped'
        uses: actions/checkout@v5
        with:
          ref: ${{ steps.pipeline-ref.outputs.ref }}
          path: .wing-commander-pipeline
      - name: Check agent changes stay inside the project folder
        id: containment
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-containment
"""
RECHECKOUT_MUTATIONS = {
    # A re-added project guard: a root lifecycle skips the pair.
    "project-guarded": (
        RECHECKED.replace("if: always() && steps.agent.outcome != 'skipped'\n        uses: actions/checkout",
                          "if: always() && steps.agent.outcome != 'skipped' && steps.project.outputs.project != ''\n        uses: actions/checkout"),
        "gated on a non-empty project"),
    "matrix-guarded": (
        RECHECKED.replace("if: always() && steps.agent.outcome != 'skipped'\n        run: rm",
                          "if: always() && steps.agent.outcome != 'skipped' && matrix.project != ''\n        run: rm"),
        "gated on a non-empty project"),
    # No pair at all.
    "pair-missing": (
        re.sub(r"      - name: Remove the pipeline checkout.*?path: \.wing-commander-pipeline\n", "", RECHECKED, flags=re.S),
        "is not followed by"),
    # success()-gated: a failed agent step skips the pair.
    "not-always": (
        RECHECKED.replace("if: always() && steps.agent.outcome != 'skipped'\n        run: rm",
                          "if: steps.agent.outcome != 'skipped'\n        run: rm"),
        "can skip after the agent ran"),
}

# A job with no containment check whose agent step is followed by pipeline
# code (the shape of the updater's, pr-conversation classify's and the
# watchdog's read-only agents) must have the pair too; one with no pipeline
# step after its agent has nothing to replace.
UNCONTAINED_UNRECHECKED = """\
jobs:
  read-only:
    steps:
      - id: pipeline-ref
        run: echo ref=x >> "$GITHUB_OUTPUT"
      - name: Agent
        id: agent
        uses: anthropics/claude-code-action@v1
      - name: Compute agent run verdict
        if: always() && steps.agent.outcome != 'skipped'
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-agent-verdict
"""
# The same job with the pair and a failed-post-agent-step lookup that names
# both pair steps; LOOKUP_UNNAMED drops the re-checkout from its candidates.
LOOKUP_NAMED = """\
jobs:
  read-only:
    steps:
      - id: pipeline-ref
        run: echo ref=x >> "$GITHUB_OUTPUT"
      - name: Agent
        id: agent
        uses: anthropics/claude-code-action@v1
      - name: Remove the pipeline checkout (post-agent)
        id: pipeline-rm
        if: always() && steps.agent.outcome != 'skipped'
        run: rm -rf -- .wing-commander-pipeline
      - name: Re-checkout pipeline repository (post-agent)
        id: pipeline-recheckout
        if: always() && steps.agent.outcome != 'skipped'
        uses: actions/checkout@v5
        with:
          ref: ${{ steps.pipeline-ref.outputs.ref }}
          path: .wing-commander-pipeline
      - name: Determine failed post-agent step
        uses: ./.wing-commander-pipeline/.github/actions/wing-commander-failed-post-agent-step
        with:
          candidates-json: >-
            [
              {"name": "Remove the pipeline checkout (post-agent)", "conclusion": "${{ steps.pipeline-rm.conclusion }}"},
              {"name": "Re-checkout pipeline repository (post-agent)", "conclusion": "${{ steps.pipeline-recheckout.conclusion }}"},
              {"name": "Fail loud on non-healthy agent verdict", "conclusion": "${{ steps.verdict-fail.conclusion }}"}
            ]
"""
LOOKUP_UNNAMED = "".join(
    line for line in LOOKUP_NAMED.splitlines(keepends=True)
    if "steps.pipeline-recheckout.conclusion" not in line)
UNCONTAINED_QUIET = """\
jobs:
  reviewer:
    steps:
      - name: Agent
        id: agent
        uses: anthropics/claude-code-action@v1
      - name: Stage the output
        run: cp out.json "$RUNNER_TEMP/out.json"
"""


def staged_clone(tmp, case):
    """A clone whose origin already holds the base commit, with the case's
    local commits on top. Returns (work, origin, base sha)."""
    origin = os.path.join(tmp, "origin.git")
    work = os.path.join(tmp, "work")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", origin], check=True, capture_output=True)
    os.makedirs(work)
    git(work, "init", "-q", "-b", "main")
    git(work, "config", "user.email", "g@example.invalid")
    git(work, "config", "user.name", "gate")
    for rel in case["base_files"]:
        path = os.path.join(work, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("x\n")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "base")
    base = rev(work, "HEAD")
    git(work, "remote", "add", "origin", origin)
    git(work, "push", "-q", "origin", "main")
    if case.get("remote_branch"):
        # Content already on another remote branch, outside P, merged in:
        # `--not --remotes` would have let it through (MF-33).
        git(work, "checkout", "-q", "-b", "other")
        for rel in case["remote_branch"]:
            with open(os.path.join(work, rel), "a", encoding="utf-8") as fh:
                fh.write("o\n")
        git(work, "commit", "-q", "-am", "other")
        git(work, "push", "-q", "origin", "other")
        git(work, "checkout", "-q", "main")
        git(work, "merge", "-q", "--no-ff", "-m", "merge other", "other")
    for rel in case.get("commit_files", []):
        path = os.path.join(work, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("y\n")
    if case.get("commit_files"):
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "agent")
    if case.get("replace_object"):
        # A planted refs/replace/* that swaps the agent's tip for a clean
        # commit inside P: git must ignore it (GIT_NO_REPLACE_OBJECTS).
        tip = rev(work, "HEAD")
        git(work, "checkout", "-q", "--detach", base)
        with open(os.path.join(work, case["project"], "clean.md"), "w", encoding="utf-8") as fh:
            fh.write("c\n")
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "clean")
        clean = rev(work, "HEAD")
        git(work, "checkout", "-q", "main")
        git(work, "replace", tip, clean)
    if case.get("evil_merge_files"):
        # A merge of a side branch that changed only P, whose merge commit
        # itself also changes the listed paths (an evil merge).
        git(work, "checkout", "-q", "-b", "side", base)
        with open(os.path.join(work, case["project"], "side.md"), "w", encoding="utf-8") as fh:
            fh.write("s\n")
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "side")
        git(work, "checkout", "-q", "main")
        git(work, "merge", "-q", "--no-ff", "--no-commit", "side")
        for rel in case["evil_merge_files"]:
            with open(os.path.join(work, rel), "a", encoding="utf-8") as fh:
                fh.write("e\n")
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "merge")
    return work, origin, base


def action_step(name, step_name):
    with open(os.path.join(ACTIONS, name, "action.yml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return next(s["run"] for s in doc["runs"]["steps"] if s.get("name") == step_name)


def check_modes(errors):
    """MF-07: wing-commander-containment's install-pre-push mode writes a
    working hook from copies of the helpers (the containment test, or with
    label-first-number intake's label-first check, which records the slug
    and refuses the push either way), and filter mode narrows a path file
    to the folder in place."""
    install = action_step("wing-commander-containment", "Install containment pre-push hook")
    base_files = ["a/b/x.md", "README.md"]
    for name, files, lf, ref, want_pushed in (
        ("containment hook allows a push inside P", ["a/b/x.md"], False, "main", True),
        ("containment hook refuses a push outside P", ["README.md"], False, "main", False),
        ("label-first hook records a valid slug and refuses the push", ["a/b/x.md"], True, "spec-draft/a/b/001-x", False),
        ("label-first hook refuses an unallocated number", ["a/b/x.md"], True, "spec-draft/a/b/002-x", False),
    ):
        with tempfile.TemporaryDirectory() as tmp:
            work, origin, _ = staged_clone(tmp, {"base_files": base_files})
            hooks = os.path.join(tmp, "hooks")
            record = os.path.join(tmp, "record")
            env = {"PROJECT": "a/b", "HOOKS_DIR": hooks, "LF_PREFIX": "spec-draft/" if lf else "",
                   "LF_NUM": "001" if lf else "", "RECORD": record if lf else "", "RUNNER_TEMP": tmp}
            r, out = run_script(install, env, work, "wing-commander-containment")
            if r.returncode != 0 or "pre-agent-sha=" not in out:
                errors.append(f"install-pre-push {name}: install failed rc={r.returncode} {r.stderr!r}")
                continue
            for rel in files:
                with open(os.path.join(work, rel), "a", encoding="utf-8") as fh:
                    fh.write("h\n")
            git(work, "commit", "-q", "-am", "agent")
            p = subprocess.run(["git", "push", "origin", "HEAD:refs/heads/" + ref], cwd=work,
                               capture_output=True, text=True, check=False)
            moved = subprocess.run(["git", "--git-dir", origin, "rev-parse", "-q", "--verify", "refs/heads/" + ref],
                                   capture_output=True, text=True, check=False).stdout.strip() == rev(work, "HEAD")
            if moved != want_pushed or (p.returncode == 0) != want_pushed:
                errors.append(f"install-pre-push {name}: push rc={p.returncode} reached origin={moved}, want {want_pushed} {p.stderr!r}")
            recorded = open(record, encoding="utf-8").read().strip() if os.path.exists(record) else ""
            want_record = "001-x" if ref.endswith("/001-x") else ""
            if lf and recorded != want_record:
                errors.append(f"install-pre-push {name}: recorded slug {recorded!r}, want {want_record!r}")
    check_trusted_dir_released(errors, install)
    flt =action_step("wing-commander-containment", "Filter paths to the project folder")
    # The second body has no trailing newline (an agent-edited manifest):
    # its last path must still be kept.
    for body in ("a/b/x.md\nREADME.md\na/bc/y.md\na/b/c/z.md\n", "a/b/x.md\nREADME.md\na/bc/y.md\na/b/c/z.md"):
        with tempfile.TemporaryDirectory() as tmp:
            paths = os.path.join(tmp, "manifest.txt")
            with open(paths, "w", encoding="utf-8") as fh:
                fh.write(body)
            r, _ = run_script(flt, {"PROJECT": "a/b", "PATHS_FILE": paths}, tmp, "wing-commander-containment")
            got = open(paths, encoding="utf-8").read().split()
            if r.returncode != 0 or got != ["a/b/x.md", "a/b/c/z.md"]:
                errors.append(f"filter: kept {got!r} from {body!r}, want ['a/b/x.md', 'a/b/c/z.md'] rc={r.returncode} {r.stderr!r}")


def check_trusted_dir_released(errors, install):
    """Review-gate round 4: install-pre-push's read-only helper directory
    gets owner write back once the check has read it, and a later install
    in the same job releases an earlier set whose check never ran, so the
    runner's cleanup of RUNNER_TEMP can remove them."""
    def writable(path):
        return bool(os.stat(path).st_mode & 0o200)

    check = action_script("wing-commander-containment")
    with tempfile.TemporaryDirectory() as tmp:
        work, _, _ = staged_clone(tmp, {"base_files": ["a/b/x.md", "README.md"]})
        env = {"PROJECT": "a/b", "HOOKS_DIR": os.path.join(tmp, "hooks"), "LF_PREFIX": "", "LF_NUM": "",
               "RECORD": "", "RUNNER_TEMP": tmp}
        r, out = run_script(install, env, work, "wing-commander-containment")
        m = re.search(r"^helpers-dir=(.*)$", out, re.M)
        if r.returncode != 0 or not m:
            errors.append(f"trusted dir release: install failed rc={r.returncode} {r.stderr!r}")
            return
        first = m.group(1)
        if writable(first):
            errors.append("trusted dir release: install-pre-push left its helper copies' directory writable during the agent step")
        r, out = run_script(install, env, work, "wing-commander-containment")
        m = re.search(r"^helpers-dir=(.*)$", out, re.M)
        if r.returncode != 0 or not m:
            errors.append(f"trusted dir release: second install failed rc={r.returncode} {r.stderr!r}")
            return
        second = m.group(1)
        if not writable(first):
            errors.append("trusted dir release: a later install-pre-push left an earlier unchecked helper directory read-only")
        with open(os.path.join(work, "a", "b", "x.md"), "a", encoding="utf-8") as fh:
            fh.write("h\n")
        r, _ = run_script(check, {"PROJECT": "a/b", "BASE_SHA": rev(work, "HEAD"), "DEFAULT_BRANCH": "main",
                                  "HELPERS_DIR": second}, work, "wing-commander-containment")
        if r.returncode != 0:
            errors.append(f"trusted dir release: check over a change inside P failed rc={r.returncode} {r.stderr!r}")
        if not writable(second):
            errors.append("trusted dir release: the check left the helper copies' directory read-only, so RUNNER_TEMP cleanup cannot remove it")


def rebase_step(step_id):
    with open(os.path.join(ROOT, ".github", "workflows", "rebase.yml"), encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    return next(s for job in doc["jobs"].values() for s in job.get("steps") or [] if s.get("id") == step_id)


def check_rebase_manifest_unquoted(errors):
    """T068 (FR-021): rebase's conflict manifest and its scope check's
    per-commit file sets list a non-ASCII name inside P as itself. Drives a
    real conflict on a/b/café.md through rebase.yml's own manifest-seeding
    line, the composite's filter mode and the real "Verify AI resolution
    scope" step. The rebased tip also touches café.md, which only the
    manifest admits -- so a quoted listing at either site abandons a valid
    resolution."""
    seed = [ln.strip() for ln in rebase_step("attempt")["run"].splitlines()
            if "--diff-filter=U" in ln and "conflict-manifest.txt" in ln]
    if len(seed) != 1:
        errors.append(f"rebase manifest: want one manifest-seeding line in the attempt step, found {len(seed)}")
        return
    verify = rebase_step("verify")["run"]
    flt = action_step("wing-commander-containment", "Filter paths to the project folder")
    name = "a/b/café.md"
    with tempfile.TemporaryDirectory() as tmp:
        work, _, _ = staged_clone(tmp, {"base_files": [name, "a/b/x.md"]})
        # The default, made explicit: a caller's own config must not hide the defect.
        git(work, "config", "core.quotepath", "true")
        git(work, "checkout", "-q", "-b", "feature")
        for rel, text in ((name, "branch\n"), ("a/b/x.md", "branch\n")):
            with open(os.path.join(work, rel), "w", encoding="utf-8") as fh:
                fh.write(text)
            git(work, "commit", "-q", "-am", "feature " + rel)
        git(work, "checkout", "-q", "main")
        with open(os.path.join(work, name), "w", encoding="utf-8") as fh:
            fh.write("main\n")
        git(work, "commit", "-q", "-am", "main moves")
        git(work, "push", "-q", "origin", "main")
        git(work, "fetch", "-q", "origin")
        git(work, "checkout", "-q", "feature")
        with open(os.path.join(tmp, "pre_tip.txt"), "w", encoding="utf-8") as fh:
            fh.write(subprocess.run(["git", "rev-list", "--reverse", "origin/main..HEAD"], cwd=work,
                                    capture_output=True, text=True, check=True).stdout)
        subprocess.run(["git", "rebase", "origin/main"], cwd=work, capture_output=True, check=False)
        env = {"RUNNER_TEMP": tmp}
        r, _ = run_script(seed[0], env, work, "wing-commander-containment")
        # The agent's resolution: reconcile the stop, then (a later stop's
        # work, as far as the scope check can tell) touch café.md again on
        # the second commit, which only the manifest admits.
        with open(os.path.join(work, name), "w", encoding="utf-8") as fh:
            fh.write("merged\n")
        git(work, "add", "-A")
        subprocess.run(["git", "-c", "core.editor=true", "rebase", "--continue"], cwd=work,
                       capture_output=True, check=False)
        with open(os.path.join(work, name), "a", encoding="utf-8") as fh:
            fh.write("again\n")
        git(work, "commit", "-q", "--amend", "-a", "--no-edit")
        manifest = os.path.join(tmp, "conflict-manifest.txt")
        r, _ = run_script(flt, {"PROJECT": "a/b", "PATHS_FILE": manifest}, tmp, "wing-commander-containment")
        kept = open(manifest, encoding="utf-8").read().split("\n")
        if r.returncode != 0 or name not in kept:
            errors.append(f"rebase manifest: filter mode dropped the conflicted {name!r} inside P (kept {kept!r}) -- the manifest is listed quoted (T068)")
            return
        env.update(SLUG="001-x", AGENT_VERDICT="healthy", SPEC_PREFIX="spec/", PROJECT="a/b",
                   MANIFEST_FILTER="success", DB="main")
        r, out = run_script(verify, env, work, "wing-commander-containment")
        if "push=true" not in out.splitlines():
            errors.append(f"rebase manifest: the scope check abandoned a resolution inside P that touched {name!r} "
                          f"-- its per-commit file sets are listed quoted (T068) {r.stdout!r}")


GUARD = os.path.join(ROOT, ".github", "scripts", "pipeline-checkout-guard.sh")


def check_trusted_checkout_excluded(errors):
    """#1030: after the pipeline-checkout guard passes a consumer checkout,
    `git add -A` no longer stages the untracked trusted checkout as a
    gitlink, and a second guard run does not duplicate the exclude line."""
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q")
        pipe = os.path.join(tmp, ".wing-commander-pipeline")
        os.makedirs(pipe)
        git(pipe, "init", "-q")
        git(pipe, "config", "user.email", "g@example.invalid")
        git(pipe, "config", "user.name", "gate")
        with open(os.path.join(pipe, "f.txt"), "w", encoding="utf-8") as fh:
            fh.write("p\n")
        git(pipe, "add", "-A")
        git(pipe, "commit", "-q", "-m", "pipe")
        for _ in range(2):
            r = subprocess.run(["bash", GUARD], cwd=tmp, capture_output=True, text=True, check=False)
            if r.returncode != 0:
                errors.append(f"trusted checkout exclude: guard failed rc={r.returncode} {r.stdout!r}")
                return
        git(tmp, "add", "-A")
        staged = subprocess.run(["git", "diff", "--cached", "--name-only"], cwd=tmp,
                                capture_output=True, text=True, check=True).stdout
        if ".wing-commander-pipeline" in staged:
            errors.append("trusted checkout exclude: `git add -A` staged .wing-commander-pipeline after the guard ran (#1030)")
        with open(os.path.join(tmp, ".git", "info", "exclude"), encoding="utf-8") as fh:
            if fh.read().count("/.wing-commander-pipeline/") != 1:
                errors.append("trusted checkout exclude: the exclude line is missing or duplicated")
    # The guard's own info/exclude must survive the append: a file whose last
    # line has no newline keeps that line intact (#1043 review).
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q")
        os.makedirs(os.path.join(tmp, ".wing-commander-pipeline"))
        excl = os.path.join(tmp, ".git", "info", "exclude")
        os.makedirs(os.path.dirname(excl), exist_ok=True)
        with open(excl, "w", encoding="utf-8") as fh:
            fh.write("*.log")
        subprocess.run(["bash", GUARD], cwd=tmp, capture_output=True, text=True, check=False)
        with open(excl, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        if "*.log" not in lines or "/.wing-commander-pipeline/" not in lines:
            errors.append(f"trusted checkout exclude: appending the exclude line corrupted an info/exclude with no trailing newline: {lines!r}")
    # #889 (found by the code review of #1044): a file that already ends in
    # a newline, or is empty, gains the line and no blank line before it.
    for before, want in (("*.log\n", "*.log\n/.wing-commander-pipeline/\n"),
                         ("", "/.wing-commander-pipeline/\n")):
        with tempfile.TemporaryDirectory() as tmp:
            git(tmp, "init", "-q")
            os.makedirs(os.path.join(tmp, ".wing-commander-pipeline"))
            excl = os.path.join(tmp, ".git", "info", "exclude")
            os.makedirs(os.path.dirname(excl), exist_ok=True)
            with open(excl, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(before)
            subprocess.run(["bash", GUARD], cwd=tmp, capture_output=True, text=True, check=False)
            with open(excl, encoding="utf-8", newline="") as fh:
                got = fh.read()
            if got != want:
                errors.append(f"trusted checkout exclude: appending to an info/exclude holding {before!r} left {got!r}, want {want!r}")
    # Single home: the guard writes info/exclude in exactly one place (#1043
    # pasted a second copy beside #1030's). The counter must ignore a comment
    # that quotes the path and see a write however it spells the path.
    if exclude_sites("# via --git-path info/exclude\nx=\"$(git rev-parse --git-path info/exclude)\"\n") != 1 \
            or exclude_sites("x=\"$(git rev-parse --git-path info/exclude)\"\necho >> .git/info/exclude\n") != 2:
        errors.append("trusted checkout exclude: the single-home counter miscounts its fixtures")
    with open(GUARD, encoding="utf-8") as fh:
        sites = exclude_sites(fh.read())
    if sites != 1:
        errors.append(f"trusted checkout exclude: {os.path.relpath(GUARD, ROOT)} names info/exclude "
                      f"on {sites} code lines; keep exactly one")


def exclude_sites(text):
    """Code (non-comment) lines of a shell script that name info/exclude."""
    return sum(1 for line in text.splitlines()
               if "info/exclude" in line and not line.lstrip().startswith("#"))


def rev(cwd, ref):
    return subprocess.run(["git", "rev-parse", ref], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def pre_push(case):
    """Run containment.sh's pre-push mode after the case's local commits."""
    with tempfile.TemporaryDirectory() as tmp:
        work, _, _ = staged_clone(tmp, case)
        line = case.get("stdin", "refs/heads/x {sha} refs/heads/x " + "0" * 40).format(sha=rev(work, "HEAD")) + "\n"
        return subprocess.run(["bash", PRE_PUSH, "pre-push", case["project"]], input=line,
                              capture_output=True, text=True, cwd=work, check=False)


def check_harden_scope(errors, data):
    """#889: containment.sh hardens git only in the modes that run git
    (trusted-base, pre-push), never in the text-only outside/inside modes,
    and removes the GIT_CONFIG_GLOBAL temp file wc_harden_git_env mktemps.

    A stub git-push-hardening.sh beside a copy of the script records each
    wc_harden_git_env call; the real one runs pre-push in a fresh TMPDIR,
    which must be empty again when the hook exits.
    """
    passing = [c for c in data.get("pre_push", {}).values() if c.get("expect") == "pass"]
    if not passing:
        errors.append("harden scope: no passing pre_push case to drive pre-push mode with")
        return
    case = passing[0]
    with tempfile.TemporaryDirectory() as tmp:
        stub_dir = os.path.join(tmp, "stub")
        os.makedirs(stub_dir)
        shutil.copy(PRE_PUSH, os.path.join(stub_dir, "containment.sh"))
        log = os.path.join(tmp, "harden.log")
        with open(os.path.join(stub_dir, "git-push-hardening.sh"), "w", encoding="utf-8") as fh:
            fh.write('wc_harden_git_env() { echo called >> "$WC_HARDEN_LOG"; }\n')
        env = dict(os.environ, WC_HARDEN_LOG=log)
        for mode in ("outside", "inside"):
            r = subprocess.run(["bash", os.path.join(stub_dir, "containment.sh"), mode, "P"],
                               input="P/a\nb\n", capture_output=True, text=True, env=env, check=False)
            if r.returncode != 0:
                errors.append(f"harden scope: {mode} mode failed rc={r.returncode} {r.stderr!r}")
            if os.path.exists(log):
                errors.append(f"harden scope: the text-only {mode} mode called wc_harden_git_env")
                os.remove(log)
        work, _, _ = staged_clone(os.path.join(tmp, "clone"), case)
        line = case.get("stdin", "refs/heads/x {sha} refs/heads/x " + "0" * 40).format(sha=rev(work, "HEAD")) + "\n"
        subprocess.run(["bash", os.path.join(stub_dir, "containment.sh"), "pre-push", case["project"]],
                       input=line, capture_output=True, text=True, cwd=work, env=env, check=False)
        if not os.path.exists(log):
            errors.append("harden scope: pre-push mode ran git without wc_harden_git_env")
        tmpdir = os.path.join(tmp, "tmpdir")
        os.makedirs(tmpdir)
        r = subprocess.run(["bash", PRE_PUSH, "pre-push", case["project"]], input=line,
                           capture_output=True, text=True, cwd=work,
                           env=dict(os.environ, TMPDIR=tmpdir), check=False)
        if r.returncode != 0:
            errors.append(f"harden scope: pre-push pass case failed rc={r.returncode} {r.stderr!r}")
        left = os.listdir(tmpdir)
        if left:
            errors.append(f"harden scope: pre-push left {left!r} in TMPDIR; remove the GIT_CONFIG_GLOBAL temp file")


def publish_stranded(case, script):
    """Run wing-commander-publish-stranded-commits' real shell after the
    case's local commits. Returns (result, push-ok, whether origin moved to
    the local tip)."""
    with tempfile.TemporaryDirectory() as tmp:
        work, origin, base = staged_clone(tmp, case)
        env = {"BEFORE_SHA": base, "WORKDIR": work, "PUSH_TOKEN": "", "PUSH_REPO": "",
               "EXPECTED_BRANCH": "", "PROJECT": case["project"]}
        r, out = run_script(script, env, tmp, "wing-commander-publish-stranded-commits")
        m = re.search(r"^push-ok=(.*)$", out, re.M)
        return r, (m.group(1) if m else ""), rev(origin, "refs/heads/main") == rev(work, "HEAD")


def main():
    with open(CASES, encoding="utf-8") as fh:
        data = json.load(fh)
    errors = []
    ta = action_script("wing-commander-tool-args")
    for name, case in data["tool_args"].items():
        got, allowed, err = tool_args(case, ta)
        if got is None:
            errors.append(f"tool_args {name}: composite failed: {err!r}")
            continue
        if "allowed" in case and allowed.split(",") != case["allowed"]:
            errors.append(f"tool_args {name}: allowed-tools {allowed!r}, want {case['allowed']!r}")
        for want in case.get("denied", []):
            for tool in ("Edit", "Write"):
                if f"{tool}({want})" not in got.split(","):
                    errors.append(f"tool_args {name}: {tool}({want}) missing from {got!r}")
        for want in case.get("denied_tools", []):
            if want not in got.split(","):
                errors.append(f"tool_args {name}: {want} missing from {got!r}")
        for bad in case.get("not_denied", []):
            if bad in got:
                errors.append(f"tool_args {name}: unexpected {bad!r} in {got!r}")
    cs = action_script("wing-commander-containment")
    for name, case in data["containment"].items():
        r = contain(case, cs)
        if case["expect"] == "pass" and r.returncode != 0:
            errors.append(f"containment {name}: expected pass, rc={r.returncode} {r.stderr!r}")
        if case["expect"] == "fail":
            if r.returncode == 0:
                errors.append(f"containment {name}: expected fail, passed")
            for p in case.get("names", []):
                if p not in r.stdout + r.stderr:
                    errors.append(f"containment {name}: output does not name {p!r}")
        if "max_ancestry_calls" in case:
            # #889: one ancestry call per moved head and tip could start
            # thousands of git processes in a step that blocks publish.
            n = sum(1 for c in r.git_calls if c in ("merge-base", "rev-list"))
            if n > case["max_ancestry_calls"] or not r.git_calls:
                errors.append(f"containment {name}: the pushed-branch check made {n} merge-base/rev-list "
                              f"call(s), want at most {case['max_ancestry_calls']} (logged {len(r.git_calls)} git call(s))")
        # A crafted file name must not end the outside-paths heredoc and
        # forge lines of its own in $GITHUB_OUTPUT.
        lines = r.github_output.splitlines()
        for bad in case.get("output_forbids_lines", []):
            if bad in lines:
                errors.append(f"containment {name}: $GITHUB_OUTPUT carries a forged line {bad!r}: {r.github_output!r}")
    for name, case in data.get("pre_push", {}).items():
        r = pre_push(case)
        if case["expect"] == "pass" and r.returncode != 0:
            errors.append(f"pre_push {name}: expected pass, rc={r.returncode} {r.stderr!r}")
        if case["expect"] == "fail":
            if r.returncode == 0:
                errors.append(f"pre_push {name}: expected the push refused, it was allowed")
            for p in case.get("names", []):
                if p not in r.stderr:
                    errors.append(f"pre_push {name}: refusal does not name {p!r}")
    ps = action_script("wing-commander-publish-stranded-commits")
    for name, case in data.get("publish_stranded", {}).items():
        r, ok, moved = publish_stranded(case, ps)
        if case["expect"] == "pass" and (ok != "true" or not moved):
            errors.append(f"publish_stranded {name}: expected the commits published, push-ok={ok!r} origin moved={moved} {r.stderr!r}")
        if case["expect"] == "fail":
            if ok != "false" or moved:
                errors.append(f"publish_stranded {name}: expected nothing published, push-ok={ok!r} origin moved={moved}")
            for p in case.get("names", []):
                if p not in r.stdout + r.stderr:
                    errors.append(f"publish_stranded {name}: refusal does not name {p!r}")
    check_trusted_checkout_excluded(errors)
    check_harden_scope(errors, data)
    check_modes(errors)
    check_rebase_manifest_unquoted(errors)
    if check_stale_folder(errors) == 0:
        errors.append("stale folder: no Edit/Write agent in a project-wired job was found -- the check has lost its subject")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "stale.yml"), "w", encoding="utf-8") as fh:
            fh.write(STALE)
        probe = []
        check_stale_folder(probe, tmp)
        if not probe:
            errors.append("stale folder: a folder resolved only before the checkout was not flagged")
    check_guidance_output(errors)
    if check_prompt_guidance(errors) == 0:
        errors.append("prompt guidance: no Edit/Write agent in a project-wired job was found -- the check has lost its subject")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "unguided.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNGUARDED)
        probe = []
        check_prompt_guidance(probe, tmp)
        if not probe:
            errors.append("prompt guidance: an Edit/Write agent with no project paragraph was not flagged")
    # The paragraph handed over in the leg's context (pr-conversation.yml):
    # accepted as shipped, flagged once the handing step reads anything else.
    shipped = open(os.path.join(ROOT, ".github", "workflows", "pr-conversation.yml"), encoding="utf-8").read()
    reads = "PROJECT_PARAGRAPH: ${{ steps.project.outputs.prompt-paragraph }}"
    for label, text, flagged in (("shipped", shipped, False),
                                 ("handover dropped", shipped.replace(reads, "PROJECT_PARAGRAPH: ''"), True)):
        if flagged and text == shipped:
            errors.append(f"prompt guidance: case {label!r} changed nothing")
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "pr-conversation.yml"), "w", encoding="utf-8") as fh:
                fh.write(text)
            probe = []
            check_prompt_guidance(probe, tmp)
            if any("carries no project paragraph" in p for p in probe) != flagged:
                errors.append(f"prompt guidance: handed-over case {label!r} was {'not ' if flagged else ''}flagged: {probe}")
    if check_preflight_project(errors) == 0:
        errors.append("preflight project: no Spec Kit preflight in a project-wired job was found -- the check has lost its subject")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "unprojected.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNPROJECTED_PREFLIGHT)
        probe = []
        check_preflight_project(probe, tmp)
        if not probe:
            errors.append("preflight project: a Spec Kit preflight with no project in a project-wired job was not flagged")
    check_wiring(errors)
    if check_rescue_scope(errors) == 0:
        errors.append("rescue scope: no stranded-commit rescue in a project-wired job was found -- the check has lost its subject")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "unscoped.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNSCOPED_RESCUE)
        probe = []
        check_rescue_scope(probe, tmp)
        if not probe:
            errors.append("rescue scope: a project-wired rescue with no project input was not flagged")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "ungated.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNGATED_RESCUE)
        probe = []
        check_rescue_scope(probe, tmp)
        if not any("MF-36" in p for p in probe):
            errors.append("rescue scope: a rescue not gated on its failed containment check was not flagged")
    if check_pipeline_recheckout(errors) == 0:
        errors.append("pipeline re-checkout: no agent in a subfolder-capable job was found -- the check has lost its subject")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "unrechecked.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNRECHECKED)
        probe = []
        check_pipeline_recheckout(probe, tmp)
        if not any("MF-46" in p for p in probe):
            errors.append("pipeline re-checkout: a re-checkout after the first pipeline composite was not flagged")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "rechecked.yml"), "w", encoding="utf-8") as fh:
            fh.write(RECHECKED)
        probe = []
        if check_pipeline_recheckout(probe, tmp) != 1 or probe:
            errors.append(f"pipeline re-checkout: the unguarded reference pair was not accepted: {probe}")
    for name, (text, expect) in RECHECKOUT_MUTATIONS.items():
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, f"{name}.yml"), "w", encoding="utf-8") as fh:
                fh.write(text)
            probe = []
            check_pipeline_recheckout(probe, tmp)
            if not any("MF-46" in p and expect in p for p in probe):
                errors.append(f"pipeline re-checkout: mutation {name!r} was not flagged ({expect!r})")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "uncontained.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNCONTAINED_UNRECHECKED)
        probe = []
        check_pipeline_recheckout(probe, tmp)
        if not any("MF-46" in p and "is not followed by" in p for p in probe):
            errors.append("pipeline re-checkout: an agent with no containment check, followed by pipeline code "
                          "and no pair, was not flagged")
    for label, text, flagged in (("named", LOOKUP_NAMED, False), ("unnamed", LOOKUP_UNNAMED, True)):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "lookup.yml"), "w", encoding="utf-8") as fh:
                fh.write(text)
            probe = []
            check_pipeline_recheckout(probe, tmp)
            if any("candidates-json does not name" in p for p in probe) != flagged or (probe and not flagged):
                errors.append(f"pipeline re-checkout: failed-step lookup fixture {label!r} "
                              f"{'was not flagged' if flagged else 'was flagged'}: {probe}")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "quiet.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNCONTAINED_QUIET)
        probe = []
        if check_pipeline_recheckout(probe, tmp) != 0 or probe:
            errors.append(f"pipeline re-checkout: an agent with no pipeline step after it was flagged: {probe}")
    if check_snapshot_freshness(errors) == 0:
        errors.append("snapshot freshness: no containment check reading helpers-dir was found -- the check has lost its subject")
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "stale-snapshot.yml"), "w", encoding="utf-8") as fh:
            fh.write(STALE_SNAPSHOT)
        probe = []
        check_snapshot_freshness(probe, tmp)
        if not any("MF-55" in p for p in probe):
            errors.append("snapshot freshness: a retry check comparing with the cycle agent's snapshot was not flagged")
    if check_guard_coverage(errors) == 0:
        errors.append("guard coverage: no Edit/Write agent in a project-wired job was found -- the check has lost its subject")
    # Self-test: the coverage check must flag an unguarded Edit/Write agent.
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(tmp, "unguarded.yml"), "w", encoding="utf-8") as fh:
            fh.write(UNGUARDED)
        probe = []
        check_guard_coverage(probe, tmp)
        if not any("no containment guard" in p for p in probe):
            errors.append("guard coverage: an unguarded Edit/Write agent in a project-wired job was not flagged")
        # Spec 145: the publishing job's check covers an agent job that can
        # push nothing, and nothing less does.
        for label, old, new, flagged in SPLIT_CASES:
            text = SPLIT_PUBLISH.replace(old, new, 1)
            if old and text == SPLIT_PUBLISH:
                errors.append(f"guard coverage: split case {label!r} changed nothing")
            split_dir = os.path.join(tmp, "split")
            os.makedirs(split_dir, exist_ok=True)
            with open(os.path.join(split_dir, "split.yml"), "w", encoding="utf-8") as fh:
                fh.write(text)
            split_probe = []
            check_guard_coverage(split_probe, split_dir)
            if any("no containment guard" in p for p in split_probe) != flagged:
                errors.append(f"guard coverage: split case {label!r} was {'not ' if flagged else ''}flagged")
        if not any("no containment pre-push hook" in p for p in probe):
            errors.append("guard coverage: a pushing agent with no pre-push hook before it was not flagged")
    if errors:
        print("verify-subfolder-containment: FAIL")
        for e in errors:
            print("  " + e)
        return 1
    print("verify-subfolder-containment: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())

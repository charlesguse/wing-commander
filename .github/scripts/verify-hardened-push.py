#!/usr/bin/env python3
"""Gate 150 -- pushes after agent code ran use the one hardened idiom (spec
095 FR-015..FR-017, FR-022).

Static half:
  1. In every covered job (COVERED_JOBS: the jobs where an agent wrote the
     checkout, or that publish what one wrote), no `run:` line invokes
     `git push`: a push goes through ./.github/actions/
     wing-commander-hardened-push, or through a composite that hardens its
     own git environment (rule 2).
  2. Every composite reachable from a covered job whose `run:` body pushes
     sources _shared/git-push-hardening.sh and calls wc_harden_git_env
     before its first `git push` (publish-stranded-commits and
     fold-commit; hardened-push.sh does the same in _shared/).
  3. Single home (FR-022): the hardening idiom (core.hooksPath,
     GIT_CONFIG_NOSYSTEM) is spelled nowhere outside
     _shared/git-push-hardening.sh -- no workflow, composite or other
     shared script pastes it.

Behavioural half: the shared script is driven against a real local git
repository and a temp bare remote with (a) a planted `pre-push` hook and
(b) a planted `url.<base>.insteadOf` rewrite aimed at a decoy remote. The
hook must not run and the push must land on the real remote, not the decoy.
And (c) a GIT_CONFIG_KEY_0 the caller already set (a container job's
safe.directory) survives the hardening: its entries are appended, never
written over -- overwriting it makes every git call in a container job
refuse the workspace as dubious ownership. The self-test runs (a) and the
shim guards again under safe.bareRepository=explicit, as the agent's
session runs git: the gate reads each fixture remote by naming its git
directory, never by discovery, which that setting refuses.

NOTE ON GATE NUMBERING: this gate was first registered as Gate 142. It is
numbered 150, not 142: 141-146 were taken by spec 110's PR #982 and 147-148
by spec 112's PR #1003, which claimed them first among the open
lifecycle branches.

Usage:
    python3 .github/scripts/verify-hardened-push.py
    python3 .github/scripts/verify-hardened-push.py --self-test
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_regex_probe import finishes  # noqa: E402
from wc_repo_files import git_env  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
FIXTURES = os.path.join(HERE, "fixtures", "095-hardened-push")
SHARED = os.path.join(ROOT, ".github", "actions", "_shared")
SCRIPT = os.path.join(SHARED, "hardened-push.sh")
HARDENING = os.path.join(SHARED, "git-push-hardening.sh")
COMPOSITE = "wing-commander-hardened-push"
# Jobs where an agent wrote the checkout, or that publish what one wrote.
# implement-publish, implement-retry-publish and implement-finish hold the App
# token and push the agents' commits and the cycle's records (spec 145 FR-007).
COVERED_JOBS = {
    "board-loop.yml": ("fix-agent", "fix", "review", "review-fixup-publish"),
    "implement.yml": ("implement-publish", "implement-retry-publish", "implement-finish"),
    "pr-conversation.yml": ("act",),
}

# git's own options may come first, some with a separate argument
# (`git -C "$dir" push`, `git -c k=v push`, `git --git-dir "$d" push`).
# A separate argument never starts with `-` here (`-C -x` reads as two
# options), so a run of options has one parse: with both readings open, a
# long run backtracks exponentially before failing. The self-test times one.
RAW_PUSH_RE = re.compile(
    r"(?<![\w-])git\s+(?:(?:-C|-c|--git-dir|--work-tree|--namespace)\s+[^-\s]\S*\s+|-\S+\s+)*push\b")
# The hardening's own spellings -- not every core.hooksPath (pr-conversation
# points it at its run-attribution hook on purpose).
IDIOM_RE = re.compile(r"GIT_CONFIG_NOSYSTEM|core\.hooksPath[\s=\"']+/dev/null"
                      r"|GIT_CONFIG_VALUE_\w*\s*[=:]\s*[\"']?/dev/null")
HARDEN_CALL = "wc_harden_git_env"
USES_RE = re.compile(r"\.github/actions/([\w-]+)/?$")
COMMENT_LINE_RE = re.compile(r"^[ \t]*#[^\n]*$", re.MULTILINE)


def _code(text):
    return COMMENT_LINE_RE.sub("", text)


def check_doc(name, doc, jobs):
    """Rule 1 over a parsed workflow's covered jobs."""
    errors = []
    all_jobs = (doc or {}).get("jobs") or {}
    for job_id in jobs:
        if job_id not in all_jobs:
            errors.append("{0}: covered job {1!r} is gone -- the push sites moved out of "
                          "view".format(name, job_id))
            continue
        for step in all_jobs[job_id].get("steps") or []:
            if not isinstance(step, dict):
                continue
            for line in _code(str(step.get("run", ""))).splitlines():
                if RAW_PUSH_RE.search(line):
                    errors.append("{0}: job {1!r} step {2!r}: raw `git push` at a covered "
                                  "site; use the {3} composite".format(
                                      name, job_id, step.get("name") or step.get("id"),
                                      COMPOSITE))
    return errors


def reachable(docs, root=ROOT):
    """{composite name: action.yml text} reachable from the covered jobs."""
    pending = []
    for name, jobs in COVERED_JOBS.items():
        all_jobs = (docs.get(name) or {}).get("jobs") or {}
        for job_id in jobs:
            for step in (all_jobs.get(job_id) or {}).get("steps") or []:
                m = USES_RE.search(str((step or {}).get("uses", "")))
                if m:
                    pending.append(m.group(1))
    found = {}
    while pending:
        comp = pending.pop()
        if comp in found:
            continue
        path = os.path.join(root, ".github", "actions", comp, "action.yml")
        with open(path, encoding="utf-8") as fh:
            found[comp] = fh.read()
        for line in found[comp].splitlines():
            m = re.search(r"uses:\s*\S*\.github/actions/([\w-]+)", line)
            if m:
                pending.append(m.group(1))
    return found


def _shell_bodies(name, text):
    """The separate shells rule 2 must judge one at a time: each `run:` of
    a composite (its exports die with that step's shell), or a whole
    script."""
    if not name.endswith((".yml", ".yaml")):
        return [text]
    try:
        doc = yaml.safe_load(text) or {}
    except yaml.YAMLError:
        return [text]
    steps = ((doc.get("runs") or {}).get("steps")) or []
    return [str(s.get("run", "")) for s in steps if isinstance(s, dict) and s.get("run")]


def composite_errors(name, text):
    """Rule 2 over one composite's (or shared script's) text: in the same
    shell as each push, the hardening is sourced and called before it."""
    for body in _shell_bodies(name, text):
        code = _code(body)
        push = RAW_PUSH_RE.search(code)
        if not push:
            continue
        harden = code.find(HARDEN_CALL)
        sourced = "git-push-hardening.sh" in code[:push.start()]
        if not sourced or harden < 0 or harden > push.start():
            return ["{0}: pushes without calling {1} from _shared/git-push-hardening.sh first, "
                    "in the same step -- a planted hook or global config would run with the "
                    "token".format(name, HARDEN_CALL)]
    return []


# Composites a covered job calls that push the agent-written checkout. Each
# must push through wc_push_from_shim when given push-token, and every
# covered call must pass one (FR-016/FR-017: an explicit destination that no
# repository-local insteadOf/pushurl can redirect).
SHIM_PUSH_COMPOSITES = ("wing-commander-publish-stranded-commits", "wing-commander-fold-commit")


def shim_push_errors(docs, root=ROOT):
    errors = []
    for comp in SHIM_PUSH_COMPOSITES:
        with open(os.path.join(root, ".github", "actions", comp, "action.yml"),
                  encoding="utf-8") as fh:
            if "wc_push_from_shim" not in _code(fh.read()):
                errors.append("{0}: pushes without wc_push_from_shim -- a repository-local "
                              "insteadOf or pushurl could redirect the token".format(comp))
    for name, jobs in COVERED_JOBS.items():
        all_jobs = (docs.get(name) or {}).get("jobs") or {}
        for job_id in jobs:
            for step in (all_jobs.get(job_id) or {}).get("steps") or []:
                uses = str((step or {}).get("uses", ""))
                if any(uses.endswith("/" + c) for c in SHIM_PUSH_COMPOSITES):
                    if not str(((step or {}).get("with") or {}).get("push-token", "")).strip():
                        errors.append("{0}: job {1!r} calls {2} without push-token, so it "
                                      "pushes to the checkout's own origin".format(
                                          name, job_id, uses.rsplit("/", 1)[-1]))
    return errors


def single_home_errors(paths):
    """Rule 3: the idiom is spelled only in git-push-hardening.sh."""
    errors = []
    for path in paths:
        if os.path.abspath(path) == os.path.abspath(HARDENING):
            continue
        with open(path, encoding="utf-8") as fh:
            for lineno, line in enumerate(_code(fh.read()).splitlines(), 1):
                if IDIOM_RE.search(line):
                    errors.append("{0}:{1}: hardening idiom pasted instead of using the {2} "
                                  "composite / git-push-hardening.sh".format(
                                      os.path.relpath(path, ROOT), lineno, COMPOSITE))
    return errors


def idiom_paths(root=ROOT):
    paths = []
    for pattern_dir, exts in ((os.path.join(root, ".github", "workflows"), (".yml", ".yaml")),
                              (os.path.join(root, ".github", "actions"), (".yml", ".yaml", ".sh"))):
        for dirpath, _dirs, files in os.walk(pattern_dir):
            paths += [os.path.join(dirpath, f) for f in files if f.endswith(exts)]
    return sorted(paths)


def _git(args, cwd, env=None):
    full = dict(git_env(), GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
    full.update(env or {})
    return subprocess.run(["git"] + args, cwd=cwd, env=full, check=True,
                          capture_output=True, text=True)


def _read_ref(where, ref):
    """-> (sha, error) for `ref` in a fixture repository. `where` names it
    explicitly (["--git-dir=<bare>"], or ["-C", <worktree>]): reading a bare
    remote by discovery (cwd=the bare directory) is refused where
    safe.bareRepository=explicit, which claude-code-action sets for the
    agent's session (#1153). The push had landed, and the refused read
    reported that it had not (#1179, #1183). An absent ref is ("", ""); a
    read git refused is an error of its own, never a wrong answer."""
    got = subprocess.run(["git"] + where + ["rev-parse", "--verify", "-q", ref],
                         env=git_env(), capture_output=True, text=True)
    if got.returncode == 0:
        return got.stdout.strip(), ""
    if got.returncode == 1 and not got.stderr.strip():
        return "", ""
    return "", "could not read {0} in {1}: {2}".format(
        ref, " ".join(where), (got.stdout + got.stderr).strip()[-300:])


def check_behaviour(push_cmd):
    """`push_cmd(workdir, env, head, branch)` runs a push; returns errors."""
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        real = os.path.join(tmp, "owner", "repo.git")
        decoy = os.path.join(tmp, "decoy.git")
        work = os.path.join(tmp, "work")
        marker = os.path.join(tmp, "hook-ran")
        for bare in (real, decoy):
            os.makedirs(bare)
            _git(["init", "--quiet", "--bare"], bare)
        os.makedirs(work)
        _git(["init", "--quiet"], work)
        _git(["config", "user.email", "t@example.invalid"], work)
        _git(["config", "user.name", "t"], work)
        with open(os.path.join(work, "f"), "w") as fh:
            fh.write("x")
        _git(["add", "f"], work)
        _git(["commit", "--quiet", "-m", "c"], work)
        head = _git(["rev-parse", "HEAD"], work).stdout.strip()
        hook = os.path.join(work, ".git", "hooks", "pre-push")
        with open(hook, "w") as fh:
            fh.write("#!/bin/sh\ntouch '{0}'\n".format(marker))
        os.chmod(hook, 0o755)
        base = "file://" + tmp
        # Rewrite the real remote URL to the decoy bare repository.
        _git(["config", "url.{0}/decoy.git.insteadOf".format(base),
              base + "/owner/repo.git"], work)
        env = {"GITHUB_REPOSITORY": "owner/repo", "PUSH_SERVER_URL": base}
        push_cmd(work, env, head, "main")
        if os.path.exists(marker):
            errors.append("planted pre-push hook ran")
        landed, err = _read_ref(["--git-dir=" + real], "refs/heads/main")
        if err:
            errors.append(err)
        elif landed != head:
            errors.append("push did not land on the real remote "
                          "(planted insteadOf redirected it)")
    return errors


def check_preserves_caller_config(hardening=HARDENING):
    """(c): a caller's GIT_CONFIG_KEY_0 survives wc_harden_git_env."""
    script = (". \"$1\"\nwc_harden_git_env\n"
              "printf '%s|%s\\n' \"$(git config --get user.name)\" "
              "\"$(git config --get core.hooksPath)\"\n")
    env = dict(git_env(), GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.name",
               GIT_CONFIG_VALUE_0="caller-entry")
    with tempfile.TemporaryDirectory() as tmp:
        out = subprocess.run(["bash", "-c", script, "harness", hardening], cwd=tmp, env=env,
                             capture_output=True, text=True).stdout.strip()
    if out != "caller-entry|/dev/null":
        return ["wc_harden_git_env does not keep the caller's GIT_CONFIG_KEY_0 and add "
                "core.hooksPath=/dev/null after it (got {0!r}) -- a container job's "
                "safe.directory entry would be lost".format(out)]
    return []


def check_shim_guards(hardening=HARDENING):
    """(d) wc_push_from_shim refuses a detached HEAD's `HEAD` as a branch
    name (the old bare `git push` refused it too), and (e) pushes from a
    linked worktree, whose objects live in the common directory."""
    errors = []
    with tempfile.TemporaryDirectory() as tmp:
        bare = os.path.join(tmp, "o", "r.git")
        os.makedirs(bare)
        _git(["init", "--quiet", "--bare"], bare)
        work = os.path.join(tmp, "work")
        os.makedirs(work)
        _git(["init", "--quiet"], work)
        _git(["-c", "user.email=t@x.invalid", "-c", "user.name=t", "commit", "--quiet",
              "--allow-empty", "-m", "c"], work)
        linked = os.path.join(tmp, "linked")
        _git(["worktree", "add", "--quiet", "--detach", linked], work)
        _git(["-c", "user.email=t@x.invalid", "-c", "user.name=t", "commit", "--quiet",
              "--allow-empty", "-m", "in the linked worktree"], linked)
        head = _git(["rev-parse", "HEAD"], linked).stdout.strip()
        env = dict(git_env(), PUSH_SERVER_URL="file://" + tmp)

        def push(branch, cwd):
            return subprocess.run(
                ["bash", "-c", '. "$1"; wc_harden_git_env; wc_push_from_shim "$2" "$3" o/r ""',
                 "harness", hardening, head, branch], cwd=cwd, env=env,
                capture_output=True, text=True)

        pushed_head = push("HEAD", linked).returncode == 0
        literal, err = _read_ref(["--git-dir=" + bare], "refs/heads/HEAD")
        if err:
            errors.append(err)
        if pushed_head or literal:
            errors.append("wc_push_from_shim pushed a branch literally named HEAD")
        got = push("main", linked)
        landed, err = _read_ref(["--git-dir=" + bare], "refs/heads/main")
        if err:
            errors.append(err)
        if got.returncode != 0 or (not err and landed != head):
            errors.append("wc_push_from_shim could not push from a linked worktree: "
                          + (got.stdout + got.stderr)[-300:])
        tracking, err = _read_ref(["-C", linked], "refs/remotes/origin/main")
        if err:
            errors.append(err)
        elif tracking != head:
            errors.append("wc_push_from_shim left the checkout's refs/remotes/origin/<branch> "
                          "behind the push, as a plain `git push origin` would not")
    return errors


def hardened_push(work, env, head, branch, script=SCRIPT):
    full = dict(git_env(), **env)
    subprocess.run(["bash", script, branch, head], cwd=work, env=full,
                   capture_output=True, text=True)


def naive_push(work, env, head, branch):
    base = env["PUSH_SERVER_URL"] + "/" + env["GITHUB_REPOSITORY"] + ".git"
    subprocess.run(["git", "push", base, "HEAD:refs/heads/" + branch], cwd=work,
                   env=dict(git_env(), GIT_CONFIG_GLOBAL=os.devnull,
                            GIT_CONFIG_NOSYSTEM="1"),
                   capture_output=True, text=True)


def explicit_bare_failures():
    """The behaviour checks, run as the agent's session runs git: with
    safe.bareRepository=explicit appended after any GIT_CONFIG_KEY_n the
    caller set (a container's safe.directory). The push lands there, so the
    checks must pass there (#1179, #1183)."""
    raw = os.environ.get("GIT_CONFIG_COUNT", "0")
    n = int(raw) if raw.isdigit() else 0
    keys = ("GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_%d" % n, "GIT_CONFIG_VALUE_%d" % n)
    saved = {k: os.environ.get(k) for k in keys}
    os.environ.update({keys[0]: str(n + 1), keys[1]: "safe.bareRepository",
                       keys[2]: "explicit"})
    try:
        with tempfile.TemporaryDirectory() as tmp:
            _git(["init", "--quiet", "--bare"], tmp)
            probe = subprocess.run(["git", "rev-parse", "--git-dir"], cwd=tmp, env=git_env(),
                                   capture_output=True, text=True)
        if probe.returncode == 0:
            return ["this git does not refuse a bare repository found by discovery under "
                    "safe.bareRepository=explicit, so the explicit-bare case tests nothing"]
        failures = ["under safe.bareRepository=explicit: " + e
                    for e in check_behaviour(hardened_push) + check_shim_guards()]
        if not any("insteadOf" in e for e in check_behaviour(naive_push)):
            failures.append("under safe.bareRepository=explicit: planted insteadOf not "
                            "detected on a naive push")
        return failures
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _load_workflows(root=ROOT):
    docs = {}
    for name in COVERED_JOBS:
        with open(os.path.join(root, ".github", "workflows", name), encoding="utf-8") as fh:
            docs[name] = yaml.safe_load(fh)
    return docs


def static_errors(docs, root=ROOT):
    errors = []
    for name, jobs in COVERED_JOBS.items():
        errors += check_doc(name, docs[name], jobs)
    for comp, text in sorted(reachable(docs, root).items()):
        errors += composite_errors(comp + "/action.yml", text)
    with open(SCRIPT, encoding="utf-8") as fh:
        errors += composite_errors("_shared/hardened-push.sh", fh.read())
    errors += single_home_errors(idiom_paths(root))
    errors += shim_push_errors(docs, root)
    return errors


def run():
    errors = (static_errors(_load_workflows()) + check_behaviour(hardened_push)
              + check_preserves_caller_config() + check_shim_guards())
    for err in errors:
        print("::error::Gate 150: " + err)
    if not errors:
        print("verify-hardened-push: ok")
    return 1 if errors else 0


def self_test():
    failures = []

    def fixture(name):
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            return yaml.safe_load(fh)

    if not check_doc("raw-push.yml", fixture("raw-push.yml"), ("publish",)):
        failures.append("raw push not detected")
    if not single_home_errors([os.path.join(FIXTURES, "pasted-idiom.yml")]):
        failures.append("pasted idiom not detected")
    if check_doc("composite-use.yml", fixture("composite-use.yml"), ("publish",)):
        failures.append("composite use rejected")
    for name, want in (("unhardened-composite.yml", True), ("hardened-composite.yml", False),
                       ("hardened-in-another-step.yml", True)):
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
            if bool(composite_errors(name, fh.read())) != want:
                failures.append("{0}: composite rule said {1}".format(name, not want))
    naive = check_behaviour(naive_push)
    if not any("hook ran" in e for e in naive):
        failures.append("planted hook not detected on a naive push")
    if not any("insteadOf" in e for e in naive):
        failures.append("planted insteadOf not detected on a naive push")
    failures += explicit_bare_failures()
    # Mutations of the shipped files, each of which must fail.
    docs = _load_workflows()
    if static_errors(docs):
        failures.append("the shipped workflows already fail: {0}".format(static_errors(docs)))
    unshimmed = _load_workflows()
    for step in unshimmed["implement.yml"]["jobs"]["implement-publish"]["steps"]:
        if "wing-commander-publish-stranded-commits" in str(step.get("uses", "")):
            step["with"].pop("push-token")
            break
    if not any("without push-token" in e for e in static_errors(unshimmed)):
        failures.append("a covered publish-stranded call without push-token not detected")
    if not RAW_PUSH_RE.search('git -C "$WORKDIR" push origin HEAD'):
        failures.append("`git -C <dir> push` not recognised as a push")
    for cmd in ("git push", "git -c k=v push", 'git --git-dir "$d" push', "git --git-dir=x push",
                "git -C dir -c k=v push", "git -C -x push", "git -q push", "git -C push"):
        if not RAW_PUSH_RE.search(cmd):
            failures.append("`{0}` not recognised as a push".format(cmd))
    for cmd in ("git pushd", "git log", "xgit push"):
        if RAW_PUSH_RE.search(cmd):
            failures.append("`{0}` misread as a push".format(cmd))
    if not finishes(RAW_PUSH_RE, "git " + "-C -! " * 40):
        failures.append("RAW_PUSH_RE takes unbounded time on a long run of git options")
    # T031: a raw push put back at each real covered site is caught there.
    for name, jobs in COVERED_JOBS.items():
        for job_id in jobs:
            mutated = _load_workflows()
            mutated[name]["jobs"][job_id]["steps"].append(
                {"name": "x", "run": "if ! git push origin \"HEAD:refs/heads/$BRANCH\"; then "
                                     "exit 1; fi\n"})
            if not any("raw `git push`" in e and "{0!r}".format(job_id) in e
                       for e in static_errors(mutated)):
                failures.append("a raw `if ! git push` in {0} {1} not detected".format(
                    name, job_id))
    with tempfile.TemporaryDirectory() as tmp:
        with open(HARDENING, encoding="utf-8") as fh:
            text = fh.read()
        overwrite = os.path.join(tmp, "git-push-hardening.sh")
        old = 'n="${GIT_CONFIG_COUNT:-0}"'
        if old not in text:
            sys.exit("::error::Gate 150 self-test: {0!r} not in git-push-hardening.sh".format(old))
        with open(overwrite, "w", encoding="utf-8") as fh:
            fh.write(text.replace(old, "n=0"))
        if not check_preserves_caller_config(overwrite):
            failures.append("a hardening that overwrites GIT_CONFIG_KEY_0 not detected")
        if check_shim_guards():
            failures.append("the shipped shim guards already fail: {0}".format(check_shim_guards()))
        for label, old_text, new_text in (
                ("the branch-name guard", "    '' | HEAD | refs/*)", "    '')"),
                ("the common-directory object path", 'common="$(git rev-parse --git-common-dir)"',
                 'common="$(git rev-parse --absolute-git-dir)"'),
                ("the remote-tracking update", 'git update-ref "refs/remotes/origin/${branch}" "$sha"',
                 "true")):
            if old_text not in text:
                sys.exit("::error::Gate 150 self-test: {0!r} not in git-push-hardening.sh"
                         .format(old_text))
            with open(overwrite, "w", encoding="utf-8") as fh:
                fh.write(text.replace(old_text, new_text))
            if not check_shim_guards(overwrite):
                failures.append("{0} removed, and nothing failed".format(label))
        shim_less = os.path.join(tmp, "hardened-push.sh")
        with open(SCRIPT, encoding="utf-8") as fh:
            ptext = fh.read()
        shim_call = 'wc_push_from_shim "$expected" "$branch" "$GITHUB_REPOSITORY" "${PUSH_TOKEN:-}"'
        if shim_call not in ptext:
            sys.exit("::error::Gate 150 self-test: {0!r} not in hardened-push.sh".format(shim_call))
        with open(shim_less, "w", encoding="utf-8") as fh:
            fh.write(ptext.replace(shim_call,
                                   'git push --no-verify "$PUSH_SERVER_URL/$GITHUB_REPOSITORY.git" '
                                   '"HEAD:refs/heads/${branch}"'))
        shutil.copy(HARDENING, overwrite)
        got = check_behaviour(lambda w, e, h, b: hardened_push(w, e, h, b, shim_less))
        if not any("insteadOf" in e for e in got):
            failures.append("a push from the workspace (no shim) not caught by the planted "
                            "insteadOf")
    for failure in failures:
        print("SELF-TEST FAIL: " + failure, file=sys.stderr)
    if failures:
        return 1
    print("verify-hardened-push self-test: ok")
    return 0


if __name__ == "__main__":
    sys.exit(self_test() if "--self-test" in sys.argv else run())

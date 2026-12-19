#!/usr/bin/env python3
"""A register-entry proposal's precondition, judged in a sandbox (spec 150,
FR-009; T-MF123 to T-MF126). Three entry points, one per place they run:

`plan` (the `precondition` job; permissions {}): trusted, runs nothing a
proposal wrote. For each selected register-entry proposal it checks the
proposal's shape (alert_proposal.check), that the patch adds the entry it
names, and -- in a private copy with the patch applied -- that the register
gains exactly that one valid entry and nothing else changes. It writes the
sandbox matrix to $GITHUB_OUTPUT as `matrix`: `[{slot, key, entry, sha}]`,
one leg per proposal that passed, slot = its index, sha the proposal's
digest from the agent job's outputs (a proposal without a matching one gets
no leg, T-MF149). A proposal that fails a
check gets no leg, so it has no verdict and publish fails it as retryable.

`prepare` (the `sandbox` job, before the untrusted step): trusted. Reads
the leg's proposal, refuses one that does not name the leg's key and entry,
applies the whole patch in a private copy only to read the entry's
`precondition` argv, then copies ONLY the precondition and fixture
directories of that copy into the checkout (the register and everything
else stay at the base commit). Writes the argv to $ARGV_FILE.

`run` (the `sandbox` job's one untrusted step, its last): inside a
`docker run` container (T-MF146: no network, nobody user, read-only root
and checkout, no capabilities, no environment from the runner, pinned
image), runs the argv from the checkout with a scrubbed environment and
no_new_privs, under the precondition timeout. Exit 0 only on a pass. Nothing reads what it writes:
the verdict is the step's `outcome`, read by a job `outputs:` expression
(T-MF124), and publish reads only that output (alert_proposals_publish
.sandbox_passes). Anything but `success` is not proven (T-MF125).
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_artifact_digest as digest  # noqa: E402
import alert_class  # noqa: E402
import alert_proposal  # noqa: E402
import decided_alert_preconditions as dap  # noqa: E402
from wc_decided_alert_register import (  # noqa: E402
    ID_RE, emit, validate_register)

# Each git call is bounded by GIT_TIMEOUT. The plan makes one `ls-files`
# and at most one apply per selected class (alert_class.CAP), so the
# precondition job's timeout-minutes must cover PLAN_WORST plus startup;
# verify-propose-alert-resolutions.py checks it.
GIT_TIMEOUT = 60
PLAN_WORST = (alert_class.CAP + 1) * GIT_TIMEOUT
# The sandbox's untrusted step: one precondition, its own full timeout.
RUN_TIMEOUT = dap.PRECONDITION_TIMEOUT

PR_SET_NO_NEW_PRIVS = 38
KEY_RE = re.compile(r"^[0-9a-f]{16}$")
# What `prepare` copies from the patched private copy into the checkout.
SANDBOX_DIRS = (alert_proposal.PRECONDITION_DIR, alert_proposal.FIXTURE_DIR)


class TreeError(RuntimeError):
    """A git call that could not run or finish: that proposal gets no leg
    (no verdict, a retryable failure) and the run goes on (T-MF25)."""


def _git(args, stdin=None, cwd=None, env=None, binary=False):
    try:
        return subprocess.run(["git", *args], input=stdin, text=not binary,
                              capture_output=True, check=False, cwd=cwd,
                              env=env, timeout=GIT_TIMEOUT)
    except (subprocess.SubprocessError, OSError) as exc:
        raise TreeError("git {0} did not finish: {1}".format(
            args[0], type(exc).__name__))


def snapshot(root):
    """{relative path: (kind, data)} of every tracked file under `root`,
    read now: kind is "link" (data the target) or "exec"/"file" (bytes)."""
    proc = _git(["ls-files", "-z"], cwd=root, binary=True)
    if proc.returncode != 0:
        raise TreeError("git ls-files failed")
    files = {}
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        rel = os.fsdecode(raw)
        path = os.path.join(root, rel)
        if os.path.islink(path):
            files[rel] = ("link", os.readlink(path))
        elif os.path.isfile(path):
            with open(path, "rb") as fh:
                data = fh.read()
            files[rel] = ("exec" if os.access(path, os.X_OK) else "file",
                          data)
    return files


def materialize(files, root):
    """Write a snapshot into the empty directory `root`."""
    for rel, (kind, data) in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if kind == "link":
            os.symlink(data, path)
            continue
        with open(path, "wb") as fh:
            fh.write(data)
        os.chmod(path, 0o755 if kind == "exec" else 0o644)


class Tree:
    """A fresh private copy of the checkout per proposal, written from a
    snapshot, where a patch is applied and read. Nothing runs in it."""

    def __init__(self, src=None):
        self.files = snapshot(str(src or dap.REPO_ROOT))
        self.root = None

    def _ensure(self):
        if self.root is None:
            self.root = tempfile.mkdtemp(prefix="wc-precondition-")
            materialize(self.files, self.root)
        return self.root

    def apply(self, patch):
        root = self._ensure()
        # No repository above the copy is consulted, nor any git config.
        env = {"PATH": os.environ.get("PATH") or os.defpath, "HOME": root,
               "GIT_CEILING_DIRECTORIES": os.path.dirname(root),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
        return _git(["apply", "-"], patch, cwd=root, env=env).returncode == 0

    def restore(self):
        if self.root is not None:
            shutil.rmtree(self.root, ignore_errors=True)
        self.root = None

    def read(self, path):
        """The file's text in the copy, or None when unreadable."""
        try:
            with open(os.path.join(self._ensure(), path),
                      encoding="utf-8") as fh:
                return fh.read()
        except (OSError, UnicodeDecodeError):
            return None


def _entries(text):
    """The register as a list, or None when it is not a JSON array."""
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, list) else None


def register_scope(base, patched, entry_id):
    """None when `patched` is `base` plus exactly one new entry named
    `entry_id`, every other entry unchanged and in place; else the reason
    (T-MF18: no sibling entry may ride along on the named entry's verdict)."""
    if base is None or patched is None:
        return "register unreadable"
    ids = lambda es: [e.get("id") if isinstance(e, dict) else None  # noqa
                      for e in es]
    if entry_id in ids(base):
        return "the named entry already exists"
    if ids(patched).count(entry_id) != 1:
        return "patch does not add the named entry once"
    rest = [e for e in patched
            if not (isinstance(e, dict) and e.get("id") == entry_id)]
    if rest != base:
        return "patch changes register entries other than the named one"
    return None


def _adds_entry(patch, entry_id):
    """The patch must ADD the entry it names, so a verdict for an existing
    entry cannot be borrowed by a patch that adds a different one."""
    if not isinstance(entry_id, str) or not entry_id:
        return False
    needle = json.dumps(entry_id)
    return any(line.startswith("+") and not line.startswith("+++")
               and '"id"' in line and needle in line
               for line in alert_proposal.patch_lines(patch))


def entry_argv(obj, tree, keep=None):
    """(argv, None) for the register entry a proposal adds, read from the
    private copy with the whole patch applied; or (None, reason). When every
    check passes, `keep(copy_root)` is called before the copy is removed
    (prepare uses it to copy the sandbox directories out)."""
    patch = obj.get("patch") if isinstance(obj, dict) else None
    if not isinstance(obj, dict) or obj.get("kind") != "register_entry" \
            or not isinstance(patch, str):
        return None, "not a register entry"
    entry_id = obj.get("entry_id")
    if not isinstance(entry_id, str) or not ID_RE.fullmatch(entry_id):
        return None, "entry id is not a register id"
    if not _adds_entry(patch, entry_id):
        return None, "patch does not add the named entry"
    try:
        base = _entries(tree.read(alert_proposal.REGISTER_PATH))
        if not tree.apply(patch):
            return None, "patch does not apply in the private copy"
        patched = _entries(tree.read(alert_proposal.REGISTER_PATH))
        why = register_scope(base, patched, entry_id)
        if why:
            return None, why
        valid, _ = validate_register(patched)
        mine = [e for e in valid if e["id"] == entry_id]
        if len(mine) != 1:
            return None, "the named entry is not a valid register entry"
        if keep is not None:
            keep(tree.root)
        return list(mine[0]["precondition"]), None
    finally:
        tree.restore()


def plan(selected, proposals_dir, tree, digests):
    """(legs, refused): legs `[{slot, key, entry, sha}]` for each selected
    register-entry proposal that passes every trusted check, `sha` being the
    proposal's digest from the agent job's outputs (`digests`), which the
    sandbox leg checks again before it reads the proposal (T-MF149);
    refused a list of `(key, reason)`."""
    legs, refused = [], []
    for c in selected:
        key = c["class_key"]
        path = os.path.join(proposals_dir, key + ".json")
        if not os.path.lexists(path):
            continue  # publish fails it (no proposal)
        why = digest.mismatch(path, digests.get(key))
        if why:
            refused.append((key, "proposal refused: " + why))
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                obj = json.load(fh)
        except (OSError, ValueError):
            continue  # publish fails it (no proposal)
        if not isinstance(obj, dict) or obj.get("kind") != "register_entry":
            continue
        if not KEY_RE.fullmatch(key):
            refused.append((key, "class key is not a class key"))
            continue
        if not alert_proposal.check(obj, {key}, {key: c["location"]})["ok"]:
            continue  # publish refuses it on shape
        try:
            argv, why = entry_argv(obj, tree)
        except TreeError:
            argv, why = None, "a git command did not finish"
        if argv is None:
            refused.append((key, why))
            continue
        legs.append({"slot": len(legs), "key": key,
                     "entry": obj["entry_id"], "sha": digests[key]})
    return legs, refused


def _output(env, name, value):
    path = env.get("GITHUB_OUTPUT", "")
    if not path:
        raise OSError("GITHUB_OUTPUT is empty")
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("{0}={1}\n".format(name, value))


def main_plan(env, tree=None):
    out_dir, proposals = env.get("HANDOFF_DIR", ""), env.get(
        "PROPOSALS_DIR", "")
    if not out_dir or not proposals:
        emit("**FAILED**: HANDOFF_DIR or PROPOSALS_DIR is empty\n", env)
        return 1
    try:
        selected = alert_proposal.read_handoff(
            os.path.join(out_dir, "selection.json"),
            ["selected", "skipped", "record"])["selected"]
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    try:
        tree = tree or Tree()
    except TreeError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    except OSError as exc:
        # T-MF104: a tracked file unreadable or gone during the snapshot.
        emit("**FAILED**: the checkout could not be snapshotted: {0}\n".format(
            type(exc).__name__), env)
        return 1
    dropped = []
    digests = digest.proposal_digests(env.get("PROPOSAL_DIGESTS", ""),
                                      dropped)
    legs, refused = plan(selected, proposals, tree, digests)
    refused += [("", d) for d in dropped]
    matrix = json.dumps(legs, separators=(",", ":"), sort_keys=True)
    alert_proposal.assert_no_alert_numbers(matrix)
    try:
        _output(env, "matrix", matrix)
    except OSError as exc:
        emit("**FAILED**: the sandbox matrix was not written: {0}\n".format(
            type(exc).__name__), env)
        return 1
    text = ("## Alert proposals: preconditions\n\n- register proposals sent "
            "to the sandbox: {0}\n".format(len(legs)))
    for key, why in refused:
        text += "- refused before the sandbox (no verdict): {0}\n".format(why)
    emit(alert_proposal.assert_no_alert_numbers(text), env)
    return 0


def copy_sandbox_dirs(src, dst):
    """Replace each of SANDBOX_DIRS under `dst` with the one under `src`
    (or remove it when `src` has none): only the proposed precondition
    scripts and fixtures reach the checkout."""
    for rel in SANDBOX_DIRS:
        target = os.path.join(dst, rel)
        if os.path.lexists(target):
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target)
            else:
                os.unlink(target)
        source = os.path.join(src, rel)
        if os.path.isdir(source):
            shutil.copytree(source, target, symlinks=True)


def main_prepare(env, tree=None, root=None):
    root = root or str(dap.REPO_ROOT)
    key, entry = env.get("CLASS_KEY", ""), env.get("ENTRY_ID", "")
    path, argv_file = env.get("PROPOSAL", ""), env.get("ARGV_FILE", "")
    if not (KEY_RE.fullmatch(key) and ID_RE.fullmatch(entry) and path
            and argv_file):
        emit("**FAILED**: the sandbox leg's key, entry or paths are unset\n",
             env)
        return 1
    # T-MF149: only the proposal the agent job uploaded (its digest, bound
    # into this leg by the plan); another leg's re-upload is refused.
    why = digest.mismatch(path, env.get("PROPOSAL_SHA256", ""))
    if why:
        emit("**FAILED**: the proposal was refused ({0})\n".format(why), env)
        return 1
    try:
        with open(path, encoding="utf-8") as fh:
            obj = json.load(fh)
    except (OSError, ValueError):
        emit("**FAILED**: the proposal is unreadable\n", env)
        return 1
    if not isinstance(obj, dict) or obj.get("class_key") != key \
            or obj.get("entry_id") != entry:
        emit("**FAILED**: the proposal does not name this leg's class and "
             "entry\n", env)
        return 1
    # The same trusted checks as the plan, then only the sandbox
    # directories of the patched copy reach the checkout.
    try:
        tree = tree or Tree(root)
        argv, why = entry_argv(obj, tree,
                               keep=lambda copy: copy_sandbox_dirs(copy, root))
    except (TreeError, OSError) as exc:
        argv, why = None, "the private copy failed: {0}".format(
            type(exc).__name__)
    if argv is None:
        emit("**FAILED**: {0}\n".format(why), env)
        return 1
    with open(argv_file, "w", encoding="utf-8") as fh:
        json.dump(argv, fh)
    return 0


def child_env(scratch):
    """The whole environment a precondition sees: nothing from the runner
    or GitHub, so it is not told where the job's files are. HOME and
    TMPDIR are `scratch`, a fresh directory under the container's /tmp
    tmpfs: the checkout is mounted read-only (T-MF146)."""
    return {"PATH": os.environ.get("PATH") or os.defpath, "HOME": scratch,
            "TMPDIR": scratch, "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1"}


def no_new_privs():
    """preexec_fn: the child (and all it starts) can gain no privilege, so
    a setuid helper such as sudo gains nothing."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl no_new_privs failed")


def main_run(env, root=None, run=None, argv_file=None):
    """Exit 0 only when the precondition passed; 1 for anything else.

    In the workflow this runs inside the sandbox container (T-MF146),
    which is given no environment from the runner, so the argv file comes
    as the command-line argument `argv_file` (relative to the read-only
    checkout); $ARGV_FILE is read only when none is given."""
    root = root or str(dap.REPO_ROOT)
    try:
        with open(argv_file or env.get("ARGV_FILE", ""),
                  encoding="utf-8") as fh:
            argv = json.load(fh)
    except (OSError, ValueError):
        return 1
    if not isinstance(argv, list) or not argv \
            or not all(isinstance(a, str) and a for a in argv):
        return 1
    if run is None:
        try:
            scratch = tempfile.mkdtemp(prefix="wc-precondition-home-")
        except OSError:
            return 1
        run = (lambda a: dap.run_precondition(
            a, RUN_TIMEOUT, cwd=root, env=child_env(scratch),
            preexec_fn=no_new_privs))
    verdict, _ = run(argv)
    return 0 if verdict == "pass" else 1


def main(argv=None, env=None):
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    mode = argv[0] if argv else "plan"
    if mode == "plan":
        return main_plan(env)
    if mode == "prepare":
        return main_prepare(env)
    if mode == "run":
        return main_run(env, argv_file=argv[1] if len(argv) > 1 else None)
    emit("**FAILED**: unknown mode\n", env)
    return 1


if __name__ == "__main__":
    sys.exit(main())

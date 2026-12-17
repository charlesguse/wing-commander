#!/usr/bin/env python3
"""The `precondition` job's entry point (spec 150, FR-009). Runs where no
token, secret or id-token exists. For each register-entry proposal it applies
the proposal's patch to a fresh private copy of the checkout (so a newly
added precondition script is the one that runs), runs that entry's
precondition there, and records `{class_key, verdict, detail}` for the
publisher in `precondition-verdicts.json`. No alert number in any value.

A proposed precondition is untrusted code, so it cannot forge a pass
(T-MF47):
- the selection and every proposal are read into memory before any
  precondition runs, so a later proposal's patch or class cannot be
  swapped; a precondition that rewrites those files fails its own proposal
  and the files are put back;
- the checkout is snapshotted into memory before any precondition runs, and
  each proposal gets a fresh copy written from that snapshot (never the
  live checkout or its .git, which a precondition could have changed);
- the child runs from that copy with a scrubbed environment (no runner,
  GitHub or handoff variable; HOME and TMPDIR are the copy) and
  no_new_privs, so a setuid helper such as sudo gains nothing;
- this process is a child subreaper: after each proposal every descendant,
  however detached, is killed and reaped, and the verdicts file is written
  only after that, replacing whatever path a precondition may have left
  there. When the sweep cannot finish, no verdicts file is written and the
  job fails (the publisher is then skipped).
"""
from __future__ import annotations

import ctypes
import functools
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_proposal  # noqa: E402
import decided_alert_preconditions as dap  # noqa: E402
from wc_decided_alert_register import (  # noqa: E402
    RegisterError, emit, read_register, validate_register)


# One deadline is shared by every proposal in the job (T-MF26): up to ten
# proposals at a full PRECONDITION_BUDGET each would outlast the job. After
# it, a proposal is `unevaluable` (a failure, retried). Each git call is
# bounded by GIT_TIMEOUT; only the apply can run past the deadline, and
# GIT_CALLS keeps the margin of three such calls for the copy and the sweep,
# so the job's timeout-minutes must cover JOB_BUDGET + GIT_CALLS *
# GIT_TIMEOUT plus startup; verify-propose-alert-resolutions.py checks it.
JOB_BUDGET = 12 * 60
GIT_TIMEOUT = 60
GIT_CALLS = 3

PR_SET_CHILD_SUBREAPER = 36
PR_SET_NO_NEW_PRIVS = 38
SWEEP_ROUNDS = 100
TAMPERED = "the precondition wrote to the job's inputs"


class TreeError(RuntimeError):
    """A git call that could not run or finish: the proposal's verdict is
    `unevaluable` (a failure, retried) and the run goes on (T-MF25)."""


class ConfineError(RuntimeError):
    """The confinement could not be set up or kept: no verdict is safe."""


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


def child_env(root):
    """The whole environment a precondition sees: nothing from the runner,
    GitHub or the handoff, so it is not told where the job's files are."""
    return {"PATH": os.environ.get("PATH") or os.defpath, "HOME": root,
            "TMPDIR": root, "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1"}


def _prctl(option, value):
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(option, value, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl {0} failed".format(option))


def no_new_privs():
    """preexec_fn: the child (and all it starts) can gain no privilege."""
    _prctl(PR_SET_NO_NEW_PRIVS, 1)


def confined_run(argv, timeout, root):
    """run_precondition from the private copy `root`, confined."""
    return dap.run_precondition(argv, timeout, cwd=root,
                                env=child_env(root), preexec_fn=no_new_privs)


def _children(pid):
    kids = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/{0}/stat".format(name)) as fh:
                stat = fh.read()
            if int(stat.rsplit(")", 1)[1].split()[1]) == pid:
                kids.append(int(name))
        except (OSError, ValueError, IndexError):
            continue
    return kids


class Reaper:
    """Makes this process the subreaper of everything it starts, so a
    precondition's detached descendants re-parent here and can be killed."""

    def __init__(self):
        try:
            _prctl(PR_SET_CHILD_SUBREAPER, 1)
        except (OSError, AttributeError) as exc:
            raise ConfineError("cannot become a child subreaper: {0}".format(
                exc))

    def sweep(self):
        """Kill and reap every descendant; True when none is left."""
        me = os.getpid()
        for _ in range(SWEEP_ROUNDS):
            kids = _children(me)
            if not kids:
                return True
            for k in kids:
                try:
                    os.kill(k, signal.SIGKILL)
                except OSError:
                    pass
            for k in kids:
                try:
                    os.waitpid(k, 0)
                except ChildProcessError:
                    pass
        return not _children(me)


class Tree:
    """The only place that touches files a precondition runs among: a fresh
    private copy per proposal, written from a snapshot taken before any
    precondition ran."""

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


def verdict_for(obj, tree, run_preconditions):
    """(verdict, detail) for one proposal object."""
    patch = obj.get("patch") if isinstance(obj, dict) else None
    if obj.get("kind") != "register_entry" or not isinstance(patch, str):
        return "unevaluable", "not a register entry"
    entry_id = obj.get("entry_id")
    if not _adds_entry(patch, entry_id):
        return "fail", "patch does not add the named entry"
    base = _entries(tree.read(alert_proposal.REGISTER_PATH))
    if not tree.apply(patch):
        # T-MF78: no precondition ran, so this is not the `fail` that
        # settles the class at once (settle:precondition). It is retryable:
        # publish records a failure, and the class settles only when the
        # retry fails too (alert_class.FAILURE_LIMIT, FR-012b).
        tree.restore()
        return "unevaluable", "patch does not apply in the private copy"
    try:
        why = register_scope(
            base, _entries(tree.read(alert_proposal.REGISTER_PATH)), entry_id)
        if why:
            return "fail", why
        return run_preconditions(entry_id)
    finally:
        tree.restore()


def _is_private_root(root):
    """True when `root` names an existing directory (the private copy)."""
    return isinstance(root, str) and bool(root) and os.path.isdir(root)


def private_root(tree):
    """The tree's private copy, or None when it has none (no `root`
    attribute, or one that is None, empty or not a directory). Never the
    live checkout (T-MF97)."""
    try:
        root = tree.root
    except AttributeError:
        return None
    return root if _is_private_root(root) else None


def run_dap(entry_id, register_path=None, evaluate=None, deadline=None,
            root=None):
    """(verdict, detail) for the named entry's precondition alone, under
    its own full time budget, cut short by the job's shared `deadline`
    (time.monotonic()) when one is given. Other entries are neither run nor
    consulted: the scope check already proved them unchanged, and their
    outcomes (or the time they take) must not decide this entry's
    verdict. The register is read from `root` (the proposal's private copy)
    and the precondition runs there, confined (T-MF47). There is no
    fallback to the live checkout (T-MF97): when `root` is None, empty or
    not a directory, the verdict is unproven and nothing runs. Only a caller
    that supplies both `register_path` and `evaluate` (a test) runs without
    a root."""
    if (evaluate is None or register_path is None) \
            and not _is_private_root(root):
        return "unproven", "no private copy to run the precondition in"
    if evaluate is None:
        evaluate = functools.partial(
            dap.evaluate, run=functools.partial(confined_run, root=root))
    if register_path is None:
        register_path = os.path.join(root, alert_proposal.REGISTER_PATH)
    try:
        data, _ = read_register(register_path)
    except RegisterError:
        return "fail", "register unreadable"
    entries, _ = validate_register(data)
    mine = [e for e in entries if e["id"] == entry_id]
    if len(mine) != 1:
        return "fail", "the named entry is not a valid register entry"
    end = time.monotonic() + dap.PRECONDITION_BUDGET
    records = evaluate(mine, deadline=end if deadline is None
                       else min(end, deadline))
    verdict = records[0][1] if records else "unevaluable"
    if verdict == "pass":
        return "pass", "ok"
    if verdict == "fail":
        return "fail", "precondition did not pass"
    if verdict == "unproven":
        # T-MF69: its own outcome, never a pass; publish holds the class
        # for the owner.
        return "unproven", "precondition could not prove its fact"
    return "unevaluable", "precondition could not be evaluated"


def _read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _put_back(path, data):
    """Replace whatever is at `path` (a file, a planted symlink) with
    `data`, or remove it when `data` is None."""
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    if data is None:
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                 0o644)
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)


def _inputs(paths):
    return {p: _read_bytes(p) for p in paths}


def _restore_inputs(saved):
    """Put back every input a precondition changed; True when any was."""
    changed = False
    for path, data in saved.items():
        if os.path.islink(path) or _read_bytes(path) != data:
            changed = True
            _put_back(path, data)
    return changed


def main(argv=None, env=None, tree=None, runner=None, clock=time.monotonic,
         reaper=None):
    env = os.environ if env is None else env
    out_dir, proposals = env.get("HANDOFF_DIR", ""), env.get(
        "PROPOSALS_DIR", "")
    if not out_dir or not proposals:
        emit("**FAILED**: HANDOFF_DIR or PROPOSALS_DIR is empty\n", env)
        return 1
    selection_path = os.path.join(out_dir, "selection.json")
    try:
        selected = alert_proposal.read_handoff(
            selection_path, ["selected", "skipped", "record"])["selected"]
    except alert_proposal.HandoffError as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    # Everything a precondition could rewrite is read before any runs
    # (T-MF47): the proposals, the selection and the checkout.
    work = []
    saved = _inputs([selection_path])
    for c in selected:
        key = c["class_key"]
        path = os.path.join(proposals, key + ".json")
        saved[path] = _read_bytes(path)
        try:
            obj = json.loads(saved[path].decode("utf-8"))
        except (AttributeError, ValueError):
            continue
        if isinstance(obj, dict) and obj.get("kind") == "register_entry":
            work.append((key, obj))
    try:
        reaper = reaper or Reaper()
        tree = tree or Tree()
    except (ConfineError, TreeError) as exc:
        emit("**FAILED**: {0}\n".format(exc), env)
        return 1
    except OSError as exc:
        # T-MF104: `snapshot` reading a tracked file that is unreadable or
        # vanished between `ls-files` and the read.
        emit("**FAILED**: the checkout could not be snapshotted: {0}\n".format(
            type(exc).__name__), env)
        return 1
    deadline = clock() + JOB_BUDGET
    # The root is read when the runner is called, after the tree applied
    # the patch into its private copy; with no private copy the verdict is
    # unproven, never a run in the live checkout (T-MF97).
    runner = runner or (lambda eid: run_dap(
        eid, deadline=deadline, root=private_root(tree)))
    out = []
    for key, obj in work:
        if clock() >= deadline:
            out.append({"class_key": key, "verdict": "unevaluable",
                        "detail": "the job's precondition time is spent"})
            continue
        try:
            v, d = verdict_for(obj, tree, runner)
        except TreeError:
            v, d = "unevaluable", "a git command did not finish"
            try:
                tree.restore()
            except TreeError:
                pass
        if not reaper.sweep():
            emit("**FAILED**: a precondition left processes that could not "
                 "be stopped; no verdict is written\n", env)
            return 1
        if _restore_inputs(saved):
            v, d = "fail", TAMPERED
        out.append({"class_key": key, "verdict": v, "detail": d})
    path = os.path.join(out_dir, "precondition-verdicts.json")
    data = json.dumps(out, indent=2, sort_keys=True)
    alert_proposal.assert_no_alert_numbers(data)
    # Written only now, when no precondition process is left, over
    # whatever one may have put at the path.
    _put_back(path, data.encode("utf-8"))
    emit("## Alert proposals: preconditions\n\n- register proposals "
         "evaluated: {0}\n".format(len(out)), env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

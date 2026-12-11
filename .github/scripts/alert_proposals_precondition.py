#!/usr/bin/env python3
"""The `precondition` job's entry point (spec 150, FR-009). Runs where no
token, secret or id-token exists. For each register-entry proposal it applies
the proposal's patch to this checkout (so a newly added precondition script
is the one that runs), runs decided_alert_preconditions against the patched
register, and records `{class_key, verdict, detail}` for the publisher in
`precondition-verdicts.json`. The checkout is restored between proposals.
No alert number in any value.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_proposal  # noqa: E402
import decided_alert_preconditions as dap  # noqa: E402
from wc_decided_alert_register import emit  # noqa: E402


class Tree:
    """The only place that touches the checkout (git)."""

    def _git(self, args, stdin=None):
        return subprocess.run(["git", *args], input=stdin, text=True,
                              capture_output=True, check=False,
                              timeout=120).returncode

    def apply(self, patch):
        return self._git(["apply", "-"], patch) == 0

    def restore(self):
        self._git(["checkout", "--", "."])
        self._git(["clean", "-fdq"])

    def read(self, path):
        """The file's text in the checkout, or None when unreadable."""
        try:
            with open(path, encoding="utf-8") as fh:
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
               for line in patch.splitlines())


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
        return "fail", "patch does not apply"
    try:
        why = register_scope(
            base, _entries(tree.read(alert_proposal.REGISTER_PATH)), entry_id)
        if why:
            return "fail", why
        return run_preconditions(entry_id)
    finally:
        tree.restore()


def run_dap(entry_id, out_path, env):
    rc = dap.main(["--out", out_path], env=env)
    try:
        with open(out_path, encoding="utf-8") as fh:
            records = json.load(fh)["verdicts"]
    except (OSError, ValueError, KeyError):
        return "unevaluable", "verdicts unreadable"
    mine = [r for r in records if r.get("entry_id") == entry_id]
    if not mine:
        return "unevaluable", "no verdict for the entry"
    if all(r["verdict"] == "pass" for r in mine) and rc == 0:
        return "pass", "ok"
    return "fail", "precondition did not pass"


def main(argv=None, env=None, tree=None, runner=None):
    env = os.environ if env is None else env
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
    tree = tree or Tree()
    tmp = os.path.join(out_dir, "dap-verdicts.json")
    out = []
    for c in selected:
        key = c["class_key"]
        try:
            with open(os.path.join(proposals, key + ".json"),
                      encoding="utf-8") as fh:
                obj = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(obj, dict) or obj.get("kind") != "register_entry":
            continue
        v, d = verdict_for(obj, tree, runner or (
            lambda eid: run_dap(eid, tmp, env)))
        out.append({"class_key": key, "verdict": v, "detail": d})
    path = os.path.join(out_dir, "precondition-verdicts.json")
    alert_proposal.assert_no_alert_numbers(json.dumps(out))
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
    emit("## Alert proposals: preconditions\n\n- register proposals "
         "evaluated: {0}\n".format(len(out)), env)
    return 0


if __name__ == "__main__":
    sys.exit(main())

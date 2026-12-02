#!/usr/bin/env python3
"""The one home of the decided-alert register refusal (spec 138 FR-011,
FR-011b to FR-011d; constitution 3.1.0, Principle X).

WHY THIS EXISTS
---------------
An entry in the decided-alert register, `.github/decided-alert-classes.json`,
takes effect only on the owner's word, as an amendment to the constitution
does (owner decision, 2026-12-01). So no bot merge may land a pull request
that touches it: neither the board loop's fix-PR merge nor its Spec Kit bump
merge (board_merge.py), nor the lifecycle review gate's auto-merge
(lifecycle_merge_preconditions.py). Both read the path, the rename rule and
the whole-file-list rule from here, never from a copy: the board loop's
`snapshot_complete` decides its files list through whole_file_list() too.

- A pull request touches the register when one of its changed files has the
  register's path, or was renamed from it (REST `previous_filename`, carried
  as `previousPath`): a rename to or from the path counts.
- The lifecycle review gate fails the condition when the changed-file list
  cannot be read in full (whole_file_list()). The board loop's own
  `snapshot_complete` condition, which reads whole_file_list() for its
  files, already refuses a partial snapshot before this one is read.
- principle_x_names_register() is the parity check FR-011d asks for, the
  same shape spec 119 chose for its hold label: the lifecycle auto-merge
  refuses while Principle X on the default branch does not name the
  register refusal among the lifecycle merge's gates, so the code never
  enforces a merge condition the constitution does not name for that class.
  The literal is the lifecycle gate's own clause: Principle X also names the
  register for the board loop's merges and under "What stays human", and
  neither of those names it as a lifecycle gate. Principle X is read only through
  wc_constitution.principle_section().

The register path is a fixed path in this repository, not a setting: a
published stage may not read `vars.*` (constitution VII), and no stage input
carries it.
"""
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wc_constitution  # noqa: E402
from wc_constitution import CONSTITUTION_PATH  # noqa: E402,F401

REGISTER_PATH = ".github/decided-alert-classes.json"
# The lifecycle gate clause Principle X carries once the amendment (#1451,
# constitution 3.1.0) is on the default branch. Only that clause has it: the
# board-loop sentence and "What stays human" say "touches the decided-alert
# register", which a check for the bare name would accept.
PRINCIPLE_X_PHRASE = "does not touch the decided-alert register"


def file_entry(rest_file):
    """A REST `pulls/{n}/files` item as `{path, previousPath?}`, the shape
    every snapshot in this repository carries."""
    entry = {"path": (rest_file or {}).get("filename")}
    if (rest_file or {}).get("previous_filename"):
        entry["previousPath"] = rest_file["previous_filename"]
    return entry


def touches(files, path):
    """True when a changed file has `path` or was renamed from it."""
    return any(path in ((f or {}).get("path"), (f or {}).get("previousPath"))
               for f in files or [])


def touches_register(files):
    return touches(files, REGISTER_PATH)


def whole_file_list(snapshot):
    """The snapshot's `files` when they were read in full at its head, else
    None. `counts` carries the pull's own `changed_files` and the head it was
    read at (`files`, `head_sha`); a list shorter or longer than that count
    (REST stops at 3000 files), a missing count, or a count read at another
    head is not a whole list."""
    files = (snapshot or {}).get("files")
    counts = (snapshot or {}).get("counts")
    head = (snapshot or {}).get("headRefOid")
    if not isinstance(files, list) or not isinstance(counts, dict) or not head:
        return None
    count = counts.get("files")
    if not isinstance(count, int) or isinstance(count, bool) or len(files) != count:
        return None
    if counts.get("head_sha") != head:
        return None
    return files


def register_untouched(snapshot):
    """The lifecycle review gate's register condition: the changed-file
    list was read in full, and no file in it touches the register."""
    files = whole_file_list(snapshot)
    return files is not None and not touches_register(files)


def principle_x_names_register(constitution_text):
    """FR-011d: Principle X's own section (never the Sync Impact Reports
    above it, never a later section) names the register refusal as a
    lifecycle merge gate (PRINCIPLE_X_PHRASE). An unreadable constitution
    (None) does not."""
    if not isinstance(constitution_text, str):
        return False
    section = wc_constitution.principle_section(constitution_text, "X")
    return section is not None and PRINCIPLE_X_PHRASE in section


def _gh(args):
    return subprocess.run(["gh"] + list(args), capture_output=True, text=True, check=True).stdout


def fetch_files(repo, pr):
    """The pull's changed files over REST, every page, with its own
    `changed_files` count and head beside them: `{"files": [...],
    "counts": {"files": N, "head_sha": sha}}`. The pull is read again after
    the pages: a head that moved while they were read leaves `head_sha`
    None, since the pages may come from either head. Raises on a failed
    read; whole_file_list() decides whether what came back is whole."""
    pull_path = "repos/{0}/pulls/{1}".format(repo, pr)
    pull = json.loads(_gh(["api", pull_path]))
    out = _gh(["api", pull_path + "/files?per_page=100",
               "--paginate", "--jq", ".[] | tojson"])
    files = [file_entry(json.loads(line)) for line in out.splitlines() if line.strip()]
    head = (pull.get("head") or {}).get("sha")
    after = (json.loads(_gh(["api", pull_path])).get("head") or {}).get("sha")
    return {"files": files,
            "counts": {"files": pull.get("changed_files"),
                       "head_sha": head if head and head == after else None}}


def fetch_constitution(repo):
    """The constitution as it is on the default branch now, or None when it
    cannot be read."""
    try:
        return _gh(["api", "repos/{0}/contents/{1}".format(repo, CONSTITUTION_PATH),
                    "-H", "Accept: application/vnd.github.raw+json"])
    except (subprocess.CalledProcessError, OSError):
        return None

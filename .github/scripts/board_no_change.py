#!/usr/bin/env python3
"""Did the board-loop fixer leave its branch unchanged? The one home for
the question board-loop.yml's fix job asks in "Hold a fix the fixer made
no change for (fix)" (#1489).

The fixer is told to commit nothing when the fix waits on work not yet on
main, and to undo anything it committed before it found that, with Edit or
Write. It has no tool that deletes a file, so a file it added can only be
emptied: the tree then differs from its base though the fixer changed
nothing. A plain `git diff --quiet BASE HEAD` would call that a change, and
the loop would push a branch that only adds empty files (found by the code
review of #1552).

So the branch counts as unchanged when every difference from the base is a
file added on the branch that is now empty: added (`A` in a
`--no-renames` raw diff, so a rename is a delete and an add, and the delete
counts), a regular file (mode 100644 or 100755), and its blob the empty
blob, zero bytes. A modified or deleted file that is on the base is always a
change, even one emptied: emptying a file main carries is real work.

    python3 board_no_change.py --base-sha SHA [--head REV]

Exits 0 when the branch is unchanged, 1 when it changed, 2 when the
comparison could not be made -- the same contract as `git diff --quiet`,
which the step used before. Prints only counts, never a path: the paths
are the agent's, and a line in the log is read for workflow commands.
"""
import argparse
import subprocess
import sys

UNCHANGED, CHANGED, UNREADABLE = 0, 1, 2
REGULAR_MODES = ("100644", "100755")


def raw_diff(base_sha, head):
    """[(status, new_mode, new_blob)] for every path that differs between
    `base_sha` and `head`. Raises subprocess.CalledProcessError or
    ValueError when git fails or the output cannot be parsed."""
    out = subprocess.run(["git", "diff-tree", "-r", "-z", "--raw", "--no-renames",
                          "--no-abbrev", base_sha, head, "--"],
                         capture_output=True, check=True).stdout
    fields = out.split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    if len(fields) % 2:
        raise ValueError("odd number of fields in git diff-tree -z output")
    entries = []
    for meta, _path in zip(fields[0::2], fields[1::2]):
        parts = meta.decode("ascii").split(" ")
        if len(parts) != 5 or not parts[0].startswith(":"):
            raise ValueError("unparseable raw diff record {0!r}".format(meta[:80]))
        entries.append((parts[4], parts[1], parts[3]))
    return entries


def empty_blob_id():
    """The empty blob's id in this repository's hash (SHA-1 or SHA-256)."""
    return subprocess.run(["git", "hash-object", "-t", "blob", "--stdin"], input=b"",
                          capture_output=True, check=True).stdout.decode("ascii").strip()


def verdict(entries, empty_blob):
    """(code, emptied_count): UNCHANGED when every entry is an added
    regular file holding the empty blob, else CHANGED."""
    for status, mode, blob in entries:
        if status != "A" or mode not in REGULAR_MODES or blob != empty_blob:
            return CHANGED, 0
    return UNCHANGED, len(entries)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--base-sha", required=True)
    parser.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
    try:
        entries = raw_diff(args.base_sha, args.head)
        code, emptied = verdict(entries, empty_blob_id() if entries else "")
    except (subprocess.CalledProcessError, OSError, ValueError, UnicodeDecodeError) as exc:
        print("board_no_change: the branch could not be compared with its base: {0}".format(
            type(exc).__name__), file=sys.stderr)
        return UNREADABLE
    if code == UNCHANGED and emptied:
        print("board_no_change: {0} file(s) added on the branch and left empty; counted as "
              "no change.".format(emptied), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())

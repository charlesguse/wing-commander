#!/bin/sh
"exec" "python3" "-I" "$0" "$@"
"""The one way a pipeline agent pushes its branch.

A Bash allow rule matches a command's text as a prefix, so a rule for a git
subcommand allows every option that subcommand takes, and a deny rule would
have to spell each one. git_read.py explains the same thing for the read-only
subcommands. This script is the push form: an agent granted it can push to
`origin`, and nothing it adds to the command changes how git runs.

What it accepts, and nothing else:

    git_push.py                       the current branch to its upstream
    git_push.py origin                the same
    git_push.py origin <refspec>...   a branch, HEAD, or <src>:<dst>

It takes no option at all, `-u` and `--set-upstream` included (#1167: they
write tracking lines into .git/config). A refspec that forces (`+x`), deletes
(`:x`) or holds anything but a plain ref name is refused too. Only branches
are pushed: each name is written out under `refs/heads/`, and a destination
under any other `refs/`, or named `HEAD` or `heads/...`, is refused. The
remote's own program is named here, so no setting picks another.

Hooks still run: the containment and run-attribution hooks depend on it.

An agent runs it by its path,
`.wing-commander-pipeline/.github/scripts/git_push.py`, from the pipeline
checkout no agent may edit (wing-commander-tool-args). Never through
`python3`: on a run a bot's pull request triggers, claude-code-action
(`restrict_untrusted_prs`) denies every interpreter command, whatever is
granted, and the stage could not push. So this file is executable, and its
second line, which Python reads as a string, has sh start `python3 -I` on it.
Not `env -S`: BusyBox's env has no `-S`, and an adopter's image may use it.
The gate verify-agent-grant-write-boundary.py fails on either change, and
when an agent step is granted `git push` itself.

A refused call exits 2 and runs nothing; otherwise git's status is returned.
"""
import os
import re
import sys

USAGE = ("usage: <pipeline checkout>/.github/scripts/git_push.py "
         "[origin [<branch> | HEAD | <src>:<dst>]...]")
REF = r"[A-Za-z0-9_][A-Za-z0-9_./-]*"
HEADS = "refs/heads/"
REFSPEC = re.compile(rf"{REF}(?::{REF})?")


def refusal(argv):
    """Why `argv` (the arguments after the script name) is refused, or None
    when it may run."""
    for arg in argv:
        if arg.startswith("-"):
            return (f"refused: {arg!r} is an option, and this script takes "
                    f"none. A new branch needs no --set-upstream: name it. "
                    f"{USAGE}")
    if argv and argv[0] != "origin":
        return f"refused: {argv[0]!r} is not the remote `origin`. {USAGE}"
    for arg in argv[1:]:
        if not REFSPEC.fullmatch(arg):
            return (f"refused: {arg!r} is not a plain branch, HEAD or "
                    f"<src>:<dst> (no force, no delete). {USAGE}")
        _, colon, dst = arg.rpartition(":")
        # `HEAD` and `heads/x` are other refs' names to git, not a branch's:
        # written out in full, each would make a stray branch.
        if ((dst.startswith("refs/") and not dst.startswith(HEADS))
                or dst.startswith("heads/") or (colon and dst == "HEAD")):
            return f"refused: {arg!r} does not push to a branch. {USAGE}"
    return None


def branch_refspec(arg):
    """`arg` with its branch names in full, so git cannot read a short name
    as any other kind of ref. `HEAD` alone is the current branch to git."""
    if arg == "HEAD":
        return arg
    src, colon, dst = arg.partition(":")

    def full(name):
        return name if name.startswith(HEADS) else HEADS + name
    return f"{src}:{full(dst)}" if colon else f"{full(src)}:{full(src)}"


def command(argv):
    """The git command line a permitted `argv` runs."""
    return ["git", "push", "--receive-pack=git-receive-pack", *argv[:1],
            *map(branch_refspec, argv[1:])]


def main(argv):
    reason = refusal(argv)
    if reason is not None:
        print(f"git_push: {reason}", file=sys.stderr)
        return 2
    os.execvp("git", command(argv))
    return 127  # not reached: execvp replaces this process or raises


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

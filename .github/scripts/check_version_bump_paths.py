#!/usr/bin/env python3
"""Version-bump path allowlist (spec 136, FR-005).

    python -I .github/scripts/check_version_bump_paths.py --base REF --head REF \
        [--release-dir DIR]
    python -I .github/scripts/check_version_bump_paths.py --base REF --head REF \
        --needs-release

`--needs-release` only answers whether the check needs --release-dir: exit 0
when the diff adds or changes a `.specify/scripts/` file, 1 when it does not
(deletions need no release), 2 when the diff cannot be read. `prepare` asks
it before fetching the release, so a bump that leaves those scripts alone
never depends on reaching github.com (finding 2 of PR #1514's round-4 review).

Allows: `.specify/**` except `.specify/memory/**`; `.claude/skills/speckit-*/**`;
`.github/actions/wing-commander-preflight/action.yml` only when every changed
line mentions SPECKIT_SUPPORTED_VERSION. Both sides of a rename are checked.
Symlinks, `..`, absolute paths, and mode changes outside `.specify/scripts`
are rejected. Exit 0 = every change allowed, 1 = at least one violation
(printed, one per line), 2 = could not read the diff or the release.

Trust boundary for `.specify/scripts/` (owner decision, 2026-12-04, PR
#1514). Credentialed stages execute those scripts, so a bump may add or
modify a file there only when the file's bytes at --head match, by sha256,
the corresponding file of the Spec Kit release being installed, and its git
mode at --head is that release file's (executable or not, read from the
checkout's executable bit): a change whose bytes match but whose executable
bit differs is rejected (`specify-scripts-not-release-mode`), and any other
change there is rejected (`specify-scripts-not-release-content`), and so is
every such change when no release content is given (`specify-scripts-
unpinned`). Deleting a file there is allowed: it adds no code. The release
content is --release-dir, a checkout of upstream's source at the release tag
that the CREDENTIALED job fetches itself from github/spec-kit -- never
anything the candidate job produced (its bundle, its install manifest) --
so the candidate can change those scripts only to upstream's own bytes for
that tag. The correspondence is upstream's installer's
(src/specify_cli/shared_infra.py at v1.4.5): `.specify/scripts/<variant>/<rel>`
is the release's `scripts/<variant>/<rel>`, and `<variant>/markdown_sections.py`
is the release's section engine, `src/specify_cli/markdown_sections.py`.
What this does not cover: the upstream tag itself (the same trust the
candidate's own install already places in it), and the rest of `.specify/`
(templates and manifests, which stages read but do not execute).
"""
import argparse
import hashlib
import os
import re
import stat
import subprocess
import sys

PREFLIGHT = ".github/actions/wing-commander-preflight/action.yml"
VERSION_MARK = "SPECKIT_SUPPORTED_VERSION"
SCRIPTS = ".specify/scripts/"
# Where upstream's installer takes a file it writes to .specify/scripts/ from,
# for the one file it does not copy from the release's scripts/ tree.
SECTION_ENGINE = ("markdown_sections.py", "src/specify_cli/markdown_sections.py")
ASSIGN = re.compile(r"^\s*(?:export\s+)?" + VERSION_MARK + r"\s*[:=]\s*['\"]?[0-9A-Za-z._-]+['\"]?\s*$")


def path_allowed(path):
    """Return (ok, reason) for a repository-relative path."""
    if not path or path.startswith("/") or "\\" in path or "\x00" in path:
        return False, "absolute-or-invalid-path"
    parts = path.split("/")
    if ".." in parts or "." in parts or "" in parts:
        return False, "dot-segment"
    if path.startswith(".specify/memory/") or path == ".specify/memory":
        return False, "forbidden-memory"
    if path.startswith(".specify/"):
        return True, ""
    if (len(parts) >= 4 and parts[0] == ".claude" and parts[1] == "skills"
            and parts[2].startswith("speckit-")):
        return True, ""
    if path == PREFLIGHT:
        return True, "preflight-line-only"
    return False, "outside-allowlist"


def preflight_lines_ok(diff_text):
    """True when every added/removed line is the version assignment itself.

    Each changed line must be `SPECKIT_SUPPORTED_VERSION: <value>` (or `=`)
    with nothing else, and added and removed counts must be equal.
    """
    added = removed = 0
    in_hunk = False
    for line in diff_text.splitlines():
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk:
            continue  # file headers (diff/index/---/+++) precede the first hunk
        if line.startswith(("+", "-")):
            if not ASSIGN.match(line[1:]):
                return False
            if line[0] == "+":
                added += 1
            else:
                removed += 1
    return added == removed


def release_paths(path):
    """The release-relative paths a `.specify/scripts/` file is installed from."""
    rel = path[len(SCRIPTS):]
    out = ["scripts/" + rel]
    parts = rel.split("/")
    if len(parts) == 2 and parts[1] == SECTION_ENGINE[0]:
        out.append(SECTION_ENGINE[1])
    return out


def scripts_changes_ok(entries, head_sha256, release_sha256, release_mode=None):
    """Pin every added/modified `.specify/scripts/` file to the release.

    head_sha256: path -> sha256 of the file's bytes at --head.
    release_sha256: release-relative path -> sha256, or None when no
    release content is available (every such change is then rejected).
    release_mode: release-relative path -> the git mode ("100755" or
    "100644") the release's file has; the head's mode must be the same one
    (finding 3 of PR #1514's round-4 review: otherwise the executable bit
    could flip on a file whose bytes match). A path missing here matches no
    mode, so a release file is never accepted on its bytes alone.
    """
    release_mode = release_mode or {}
    problems = []
    for e in entries:
        path = e["path"]
        if e["status"].startswith("D") or not path.startswith(SCRIPTS):
            continue
        if release_sha256 is None:
            problems.append(f"{path}: specify-scripts-unpinned")
            continue
        rels = [r for r in release_paths(path) if r in release_sha256]
        same = [r for r in rels if release_sha256[r] == head_sha256.get(path)]
        if not rels:
            problems.append(f"{path}: specify-scripts-not-in-release")
        elif not same:
            problems.append(f"{path}: specify-scripts-not-release-content")
        elif not any(release_mode.get(r) == e["new_mode"] for r in same):
            problems.append(f"{path}: specify-scripts-not-release-mode")
    return problems


def needs_release(entries):
    """True when an entry adds or changes a `.specify/scripts/` file: the
    entries scripts_changes_ok pins to the release."""
    return any(not e["status"].startswith("D") and e["path"].startswith(SCRIPTS)
               for e in entries)


def check_entries(entries, preflight_diff="", head_sha256=None, release_sha256=None,
                  release_mode=None):
    """entries: dicts {status, old_mode, new_mode, path, old_path|None}."""
    problems = scripts_changes_ok(entries, head_sha256 or {}, release_sha256, release_mode)
    for e in entries:
        paths = [e["path"]] + ([e["old_path"]] if e.get("old_path") else [])
        for p in paths:
            ok, why = path_allowed(p)
            if not ok:
                problems.append(f"{p}: {why}")
            elif why == "preflight-line-only" and not preflight_lines_ok(preflight_diff):
                problems.append(f"{p}: preflight-change-beyond-version-line")
        modes = {e["old_mode"], e["new_mode"]}
        if "120000" in modes:
            problems.append(f"{e['path']}: symlink")
        if "160000" in modes:
            problems.append(f"{e['path']}: submodule")
        if (e["old_mode"] != e["new_mode"] and "000000" not in modes
                and not e["path"].startswith(".specify/scripts/")):
            problems.append(f"{e['path']}: mode-change")
        if (e["old_mode"] == "000000" and e["new_mode"] == "100755"
                and not e["path"].startswith(".specify/scripts/")):
            problems.append(f"{e['path']}: new-executable")
        if e["status"].startswith("T"):
            problems.append(f"{e['path']}: type-change")
    return problems


def parse_raw(raw):
    """Parse `git diff --raw -z -M` output."""
    tokens = raw.split("\0")
    entries, i = [], 0
    while i < len(tokens):
        head = tokens[i]
        if not head.startswith(":"):
            i += 1
            continue
        fields = head[1:].split()
        old_mode, new_mode, status = fields[0], fields[1], fields[4]
        if status[0] in "RC":
            entries.append({"status": status, "old_mode": old_mode, "new_mode": new_mode,
                            "old_path": tokens[i + 1], "path": tokens[i + 2]})
            i += 3
        else:
            entries.append({"status": status, "old_mode": old_mode, "new_mode": new_mode,
                            "old_path": None, "path": tokens[i + 1]})
            i += 2
    return entries


def _git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def _git_bytes(*args):
    return subprocess.run(["git", *args], capture_output=True, check=True).stdout


def _release_file_sha256(release_dir, rel):
    """(sha256, git mode) of a regular file under release_dir, or None.

    Never follows a link. The mode is "100755" when the checkout's file has
    its owner executable bit (git checks a 100755 blob out executable) and
    "100644" otherwise.
    """
    cur = os.path.realpath(release_dir)
    parts = rel.split("/")
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        try:
            if not stat.S_ISDIR(os.lstat(cur).st_mode):
                return None
        except OSError:
            return None
    try:
        fd = os.open(os.path.join(cur, parts[-1]), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            return None
        mode = "100755" if fst.st_mode & stat.S_IXUSR else "100644"
        digest = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            digest.update(chunk)
        return digest.hexdigest(), mode
    finally:
        os.close(fd)


def scripts_hashes(entries, head, release_dir):
    """What scripts_changes_ok compares: the head's bytes, and the release's
    bytes and modes."""
    head_sha, release_sha, release_mode = {}, ({} if release_dir else None), {}
    for e in entries:
        path = e["path"]
        if e["status"].startswith("D") or not path.startswith(SCRIPTS):
            continue
        if e["new_mode"] in ("100644", "100755"):
            head_sha[path] = hashlib.sha256(_git_bytes("cat-file", "blob", f"{head}:{path}")).hexdigest()
        if release_dir:
            for rel in release_paths(path):
                found = _release_file_sha256(release_dir, rel)
                if found:
                    release_sha[rel], release_mode[rel] = found
    return head_sha, release_sha, release_mode


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True)
    ap.add_argument("--release-dir", default="",
                    help="checkout of the Spec Kit release being installed, "
                         "fetched by the credentialed job (see the docstring)")
    ap.add_argument("--needs-release", action="store_true",
                    help="exit 0 when the diff adds or changes a .specify/scripts/ "
                         "file (the check then needs --release-dir), 1 when not")
    args = ap.parse_args(argv)
    if args.needs_release:
        try:
            entries = parse_raw(_git("diff", "--raw", "-z", "-M", args.base, args.head))
        except (subprocess.CalledProcessError, OSError) as exc:
            print(f"cannot read diff: {exc}")
            return 2
        return 0 if needs_release(entries) else 1
    if args.release_dir and not os.path.isdir(args.release_dir):
        print(f"cannot read the release content: {args.release_dir} is not a directory")
        return 2
    try:
        raw = _git("diff", "--raw", "-z", "-M", args.base, args.head)
        entries = parse_raw(raw)
        pdiff = ""
        if any(PREFLIGHT in (e["path"], e.get("old_path")) for e in entries):
            pdiff = _git("diff", "-U0", args.base, args.head, "--", PREFLIGHT)
        head_sha, release_sha, release_mode = scripts_hashes(entries, args.head, args.release_dir)
    except (subprocess.CalledProcessError, OSError) as exc:
        print(f"cannot read diff: {exc}")
        return 2
    problems = check_entries(entries, pdiff, head_sha, release_sha, release_mode)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Artifact digests between the propose-alert-resolutions jobs (spec 150,
T-MF148, T-MF149). The one home of computing and checking them.

A producing job records the sha256 of each file a trusted job will consume
in its job `outputs:` at upload time (`main`, which writes NAME=<hex> to
$GITHUB_OUTPUT, or NAME=absent when the file is not there). A consuming job
compares each downloaded file with `needs.<job>.outputs` (`mismatch`) and
refuses a file whose digest is missing or different: an artifact is
uploaded under the run's runtime token, so a name alone does not say which
job wrote it. The agent job's proposal digests come one per matrix slot,
`d<slot>` = `<class_key>:<hex>` (`proposal_digests`).
Stdlib only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

HEX = re.compile(r"^[0-9a-f]{64}$")
ABSENT = "absent"
SLOTS = 10  # the agent job's outputs d0..d9 (alert_class.CAP legs)
_KEY = re.compile(r"^[0-9a-f]{16}$")
_SLOT = re.compile(r"^d([0-9])$")


def sha256(path):
    """The file's sha256 hex, or None when there is no file. Any other read
    failure raises OSError."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    except FileNotFoundError:
        return None
    return h.hexdigest()


def mismatch(path, want):
    """None when the file at `path` exists and its sha256 is exactly `want`;
    else why not. A missing or malformed `want` (the producer never recorded
    one) is never a match: fail closed."""
    if not isinstance(want, str) or not HEX.fullmatch(want):
        return "no recorded digest"
    try:
        got = sha256(path)
    except OSError as exc:
        return "unreadable ({0})".format(type(exc).__name__)
    if got is None:
        return "file missing"
    return None if got == want else "digest mismatch"


def proposal_digests(outputs_text, dropped=None):
    """{class_key: hex or ABSENT} from `toJSON(needs.agent.outputs)`. Each
    `d<slot>` is `<class_key>:<hex>` (or `:absent`); an unreadable value or
    a class named by two slots is noted in `dropped` and gives that class no
    digest, so its proposal is refused."""
    dropped = [] if dropped is None else dropped
    try:
        outputs = json.loads(outputs_text or "{}")
    except ValueError:
        dropped.append("the proposal digests are not valid JSON")
        return {}
    if not isinstance(outputs, dict):
        dropped.append("the proposal digests have the wrong shape")
        return {}
    out, seen = {}, {}
    for name, value in sorted(outputs.items()):
        if not _SLOT.match(str(name)) or value in ("", None):
            continue
        key, _, digest = str(value).partition(":")
        if not _KEY.fullmatch(key) or not (HEX.fullmatch(digest)
                                           or digest == ABSENT):
            dropped.append("proposal digest {0} is malformed".format(name))
            continue
        seen.setdefault(key, []).append(name)
        out[key] = digest
    for key, names in seen.items():
        if len(names) > 1:
            out.pop(key, None)
            dropped.append("proposal digests {0} repeat one class".format(
                ", ".join(names)))
    return out


def main(argv=None, env=None):
    """`alert_artifact_digest.py NAME=PATH ...`: append NAME=<sha256 hex>
    (NAME=absent for no file) to $GITHUB_OUTPUT for each pair."""
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    lines = []
    for pair in argv:
        name, sep, path = pair.partition("=")
        if not sep or not re.fullmatch(r"[a-z0-9_]+", name) or not path:
            print("::error::alert_artifact_digest: bad argument")
            return 1
        try:
            digest = sha256(path)
        except OSError as exc:
            print("::error::alert_artifact_digest: {0} unreadable ({1})".format(
                name, type(exc).__name__))
            return 1
        lines.append("{0}={1}\n".format(name, digest or ABSENT))
    out = env.get("GITHUB_OUTPUT", "")
    if not out or not lines:
        print("::error::alert_artifact_digest: nothing to write, or "
              "GITHUB_OUTPUT is empty")
        return 1
    with open(out, "a", encoding="utf-8") as fh:
        fh.writelines(lines)
    return 0


if __name__ == "__main__":
    sys.exit(main())

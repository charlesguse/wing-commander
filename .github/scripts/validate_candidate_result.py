#!/usr/bin/env python3
"""Validate a candidate result envelope as DATA (spec 136, FR-003/FR-004).

The single home of envelope validation. Credentialed jobs call:

    python -I .github/scripts/validate_candidate_result.py --kind K --dir D

with the claim and attempt in the environment, never in run: text:

    CANDIDATE_CLAIM   the producing job's output claim: true, false or ''
    WANT_ATTEMPT      the producing job's diagnostics-attempt
    GITHUB_RUN_ID     the current run id
    WANT_VERSION      (optional) the candidate version to require

Outputs (to $GITHUB_OUTPUT when set, and printed): accepted, refusal-reason,
action. Exit 0 only when action is `proceed`; every refusal and every failure
claim is `failure-arm` and exits 1.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import sys

ENVELOPE_NAME = "candidate-result.json"
ENVELOPE_MAX = 64 * 1024
PAYLOAD_MAX = {
    "prepare-diff": 10 * 1024 * 1024,
    "verify": 1024 * 1024,
    "e2e-agent": 1024 * 1024,
}
KEYS = {"schema", "kind", "run-id", "run-attempt", "version", "outcome",
        "payload", "diagnostics"}
PAYLOAD_KEYS = {"name", "sha256", "bytes"}
DIGITS = re.compile(r"^[0-9]+$")
SHA = re.compile(r"^[0-9a-f]{64}$")


def _refuse(reason):
    return {"accepted": False, "refusal-reason": reason, "action": "failure-arm"}


def validate(kind, directory, claim, want_attempt, run_id, want_version=""):
    """Return the Validation outcome dict; never raises on bad input."""
    if kind not in PAYLOAD_MAX:
        return _refuse("malformed")
    if claim not in ("true", "false", ""):
        return _refuse("claim-disagrees")
    if not isinstance(want_attempt, str) or not DIGITS.match(want_attempt):
        # A skipped producer leaves its attempt output empty: not a stale claim.
        return _refuse("malformed")
    failure_claim = claim == "false"
    path = os.path.join(directory, ENVELOPE_NAME)
    try:
        st = os.lstat(path)
    except OSError:
        return _refuse("missing")
    if not stat.S_ISREG(st.st_mode):
        return _refuse("path-violation")
    if st.st_size > ENVELOPE_MAX:
        return _refuse("oversized")
    # Same discipline as the payload below: never follow a link swapped in
    # after the lstat, check the opened file is the one lstat saw, and read
    # at most the bound from the descriptor (a file that grew after the
    # lstat is refused, not read whole).
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return _refuse("path-violation")
    try:
        fst = os.fstat(fd)
        if (not stat.S_ISREG(fst.st_mode)
                or (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino)):
            return _refuse("path-violation")
        chunks, remaining = [], ENVELOPE_MAX + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError:
        return _refuse("malformed")
    finally:
        os.close(fd)
    raw = b"".join(chunks)
    if len(raw) > ENVELOPE_MAX:
        return _refuse("oversized")
    try:
        env = json.loads(raw.decode("utf-8"))
    except ValueError:
        return _refuse("malformed")
    if not isinstance(env, dict) or set(env) != KEYS:
        return _refuse("malformed")
    if env["schema"] != 1 or isinstance(env["schema"], bool):
        return _refuse("malformed")
    if env["kind"] != kind:
        return _refuse("malformed")
    for key in ("run-id", "run-attempt"):
        if not isinstance(env[key], str) or not DIGITS.match(env[key]):
            return _refuse("malformed")
    if not isinstance(env["version"], str) or env["outcome"] not in ("pass", "fail"):
        return _refuse("malformed")
    diag = env["diagnostics"]
    if not isinstance(diag, str) or len(diag) > 4096:
        return _refuse("malformed")
    payload = env["payload"]
    if (not isinstance(payload, dict) or set(payload) != PAYLOAD_KEYS
            or not isinstance(payload["name"], str)
            or not isinstance(payload["sha256"], str)
            or not SHA.match(payload["sha256"])
            or not isinstance(payload["bytes"], int)
            or isinstance(payload["bytes"], bool) or payload["bytes"] < 0):
        return _refuse("malformed")
    if env["run-id"] != str(run_id):
        return _refuse("wrong-run")
    if env["run-attempt"] != str(want_attempt):
        return _refuse("stale-attempt")
    if want_version and env["version"] != want_version:
        return _refuse("wrong-version")
    name = payload["name"]
    if (not name or name == ENVELOPE_NAME or "/" in name or "\\" in name
            or name in (".", "..") or "\x00" in name):
        return _refuse("path-violation")
    if payload["bytes"] > PAYLOAD_MAX[kind]:
        return _refuse("oversized")
    ppath = os.path.join(directory, name)
    try:
        pst = os.lstat(ppath)
    except OSError:
        return _refuse("missing")
    if not stat.S_ISREG(pst.st_mode):
        return _refuse("path-violation")
    if pst.st_size > PAYLOAD_MAX[kind]:
        return _refuse("oversized")
    if pst.st_size != payload["bytes"]:
        return _refuse("hash-mismatch")
    digest = hashlib.sha256()
    try:
        fd = os.open(ppath, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return _refuse("path-violation")
    try:
        fst = os.fstat(fd)
        if (not stat.S_ISREG(fst.st_mode) or fst.st_size != payload["bytes"]
                or (fst.st_dev, fst.st_ino) != (pst.st_dev, pst.st_ino)):
            return _refuse("hash-mismatch")
        remaining = payload["bytes"] + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            digest.update(chunk)
            remaining -= len(chunk)
    finally:
        os.close(fd)
    if digest.hexdigest() != payload["sha256"]:
        return _refuse("hash-mismatch")
    # The artifact is well-formed. A failure claim takes the failure arm
    # whatever it says; a pass is acted on only when claim and artifact agree.
    if failure_claim:
        return {"accepted": True, "refusal-reason": "", "action": "failure-arm"}
    if claim != "true" or env["outcome"] != "pass":
        return _refuse("claim-disagrees")
    return {"accepted": True, "refusal-reason": "", "action": "proceed"}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", required=True)
    ap.add_argument("--dir", required=True)
    args = ap.parse_args(argv)
    env = os.environ
    result = validate(args.kind, args.dir, env.get("CANDIDATE_CLAIM", ""),
                      env.get("WANT_ATTEMPT", ""), env.get("GITHUB_RUN_ID", ""),
                      env.get("WANT_VERSION", ""))
    lines = [f"accepted={str(result['accepted']).lower()}",
             f"refusal-reason={result['refusal-reason']}",
             f"action={result['action']}"]
    out = env.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0 if result["action"] == "proceed" else 1


if __name__ == "__main__":
    sys.exit(main())

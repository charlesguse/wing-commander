#!/usr/bin/env python3
"""Approval point tool (spec 137, contracts/approval-point.md).

Commands: record / verify / diff, each with --spec-dir D. Hash is over the raw
bytes of spec.md as carried by refs/pull/N/head; no normalisation.

GitHub is reached through `load_pr()`. With --fixture FILE (gate use) the PR
record comes from a JSON file instead:
  {"pr": {"number","merged","head_ref","base_ref","merge_commit","merged_by",
          "merged_at","merged_by_is_bot","maintainer"},
   "approved_spec": "text" | null}
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys

HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
DRAFT_PREFIX = "spec-draft/"
SPEC_PREFIX = "spec/"


def sha(b):
    return hashlib.sha256(b).hexdigest()


def _gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True).stdout


def load_pr(n, spec_dir, fixture):
    """Return (pr dict, approved spec bytes or None)."""
    if fixture:
        with open(fixture, encoding="utf-8") as f:
            d = json.load(f)
        t = d.get("approved_spec")
        return d["pr"], (t.encode() if t is not None else None)
    v = json.loads(_gh("pr", "view", str(n), "--json",
                       "number,state,headRefName,baseRefName,mergeCommit,mergedBy,mergedAt"))
    pr = {
        "number": v["number"], "merged": v["state"] == "MERGED",
        "head_ref": v["headRefName"], "base_ref": v["baseRefName"],
        "merge_commit": (v.get("mergeCommit") or {}).get("oid"),
        "merged_by": (v.get("mergedBy") or {}).get("login"),
        "merged_by_is_bot": ((v.get("mergedBy") or {}).get("login") or "").endswith("[bot]"),
        "merged_at": v.get("mergedAt"),
        "maintainer": False,
    }
    login = pr["merged_by"]
    if login and not pr["merged_by_is_bot"]:
        try:
            repo = os.environ.get("GITHUB_REPOSITORY", "")
            perm = json.loads(_gh("api", f"repos/{repo}/collaborators/{login}/permission"))
            # `permission` is the legacy field and reports the maintain role as
            # write; role_name carries the real role.
            pr["maintainer"] = (perm.get("role_name") or perm.get("permission")) in (
                "admin", "maintain")
        except (subprocess.CalledProcessError, ValueError):
            pr["maintainer"] = False
    try:
        subprocess.run(["git", "fetch", "origin", f"refs/pull/{n}/head"], check=True,
                       capture_output=True)
        body = subprocess.run(["git", "show", f"FETCH_HEAD:{spec_dir}/spec.md"], check=True,
                              capture_output=True).stdout
    except subprocess.CalledProcessError:
        body = None
    return pr, body


def meta_path(spec_dir):
    return os.path.join(spec_dir, "spec-meta.json")


def read_meta(spec_dir):
    with open(meta_path(spec_dir), encoding="utf-8") as f:
        return json.load(f)


def current_bytes(spec_dir):
    with open(os.path.join(spec_dir, "spec.md"), "rb") as f:
        return f.read()


def cmd_record(a):
    pr, body = load_pr(a.pr, a.spec_dir, a.fixture)
    why = []
    if not pr.get("merged"):
        why.append("PR is not merged")
    if not str(pr.get("head_ref", "")).startswith(DRAFT_PREFIX):
        why.append("head ref lacks the draft prefix")
    head_ref = str(pr.get("head_ref", ""))
    if not str(pr.get("base_ref", "")).startswith(SPEC_PREFIX):
        why.append("base ref lacks the spec prefix")
    elif head_ref.startswith(DRAFT_PREFIX) and pr.get("base_ref") != SPEC_PREFIX + head_ref[len(DRAFT_PREFIX):]:
        why.append("base ref does not match the head's slug")
    if pr.get("merged_by_is_bot") or not pr.get("merged_by"):
        why.append("merger is the bot or unknown")
    elif not pr.get("maintainer"):
        why.append("merger is not a maintainer")
    if body is None:
        why.append("spec.md not recoverable from the PR head")
    if why:
        print("record refused: " + "; ".join(why), file=sys.stderr)
        return 2
    rec = {"spec_sha256": sha(body), "pr": pr["number"], "merge_commit": pr["merge_commit"],
           "merged_by": pr["merged_by"], "merged_at": pr["merged_at"]}
    meta = read_meta(a.spec_dir)
    if "approval" in meta:
        if meta["approval"] == rec:
            print("approval already recorded (identical)")
            return 0
        print("record refused: conflicting approval already recorded", file=sys.stderr)
        return 3
    meta["approval"] = rec
    with open(meta_path(a.spec_dir), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
        f.write("\n")
    print(f"approval recorded: {rec['spec_sha256']}")
    return 0


def justified(spec_dir, cur):
    p = os.path.join(spec_dir, "approval-justifications.json")
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            items = json.load(f)
        for e in items:
            if (e.get("covers_spec_sha256") == cur and str(e.get("text", "")).strip()
                    and e.get("stage") in ("implement", "converge")):
                return e
    except (ValueError, AttributeError, TypeError):
        return None
    return None


def compute(a):
    """Return (verdict dict, approved bytes, current bytes)."""
    v = {"state": "unreadable", "approved_sha256": None, "current_sha256": None, "reasons": []}
    try:
        ap = read_meta(a.spec_dir).get("approval")
        cur = current_bytes(a.spec_dir)
    except (OSError, ValueError):
        v["reasons"].append("spec-meta.json or spec.md unreadable")
        return v, None, None
    v["current_sha256"] = sha(cur)
    if not isinstance(ap, dict) or not HEX64.match(str(ap.get("spec_sha256", ""))) \
            or not isinstance(ap.get("pr"), int) or not HEX40.match(str(ap.get("merge_commit", ""))):
        v["reasons"].append("approval record missing or malformed")
        return v, None, cur
    v["approved_sha256"] = ap["spec_sha256"]
    try:
        pr, body = load_pr(ap["pr"], a.spec_dir, a.fixture)
    except Exception as e:  # noqa: BLE001 - any read failure is unreadable
        v["reasons"].append(f"GitHub record unreadable: {e}")
        return v, None, cur
    if body is None:
        v["reasons"].append("approved content not recoverable from the PR refs")
        return v, None, cur
    dis = [k for k, pk in (("merge_commit", "merge_commit"), ("merged_by", "merged_by"),
                           ("merged_at", "merged_at")) if ap.get(k) != pr.get(pk)]
    if sha(body) != ap["spec_sha256"]:
        dis.append("spec_sha256")
    if not pr.get("merged") or pr.get("merged_by_is_bot") or not pr.get("maintainer"):
        dis.append("merge state")
    if dis:
        v["state"] = "disagrees"
        v["reasons"].append("stored record differs from GitHub: " + ", ".join(dis))
        return v, None, cur
    if v["current_sha256"] == ap["spec_sha256"]:
        v["state"] = "unchanged"
    elif justified(a.spec_dir, v["current_sha256"]):
        v["state"] = "changed-cleared"
    else:
        v["state"] = "changed-open"
    return v, body, cur


CODES = {"unchanged": 0, "changed-cleared": 0, "changed-open": 10, "unreadable": 11,
         "disagrees": 11}


def cmd_verify(a):
    v, _, _ = compute(a)
    print(json.dumps(v))
    return CODES[v["state"]]


def cmd_diff(a):
    v, body, cur = compute(a)
    if v["state"] in ("unreadable", "disagrees") or body is None:
        print("diff refused: approved content unrecoverable: " + "; ".join(v["reasons"]),
              file=sys.stderr)
        return 11
    sys.stdout.writelines(difflib.unified_diff(
        body.decode(errors="replace").splitlines(True),
        cur.decode(errors="replace").splitlines(True), "approved/spec.md", "current/spec.md"))
    j = justified(a.spec_dir, v["current_sha256"])
    if j:
        print(f"\nJustification ({j['stage']}, {j.get('at')}): {j['text']}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("record", "verify", "diff"))
    p.add_argument("--spec-dir", required=True)
    p.add_argument("--pr", type=int)
    p.add_argument("--fixture")
    a = p.parse_args(argv)
    if a.command == "record" and a.pr is None and not a.fixture:
        p.error("record needs --pr")
    try:
        return {"record": cmd_record, "verify": cmd_verify, "diff": cmd_diff}[a.command](a)
    except Exception as e:  # noqa: BLE001
        print(f"internal error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

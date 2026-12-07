#!/usr/bin/env python3
"""Approval point tool (spec 137, contracts/approval-point.md).

Commands: record / verify / diff, each with --spec-dir D; find-pr --slug S;
review-finding --spec-dir D --round N. Hash is over the raw bytes of spec.md
as carried by the merged draft PR's head commit; no normalisation.
--spec-prefix / --draft-prefix name the configured branch prefixes (the
stages' spec-prefix and spec-draft-prefix inputs); they default to spec/ and
spec-draft/.

GitHub is reached through `load_pr()` and `find_merged_draft()`. With
--fixture FILE (gate use) the records come from a JSON file instead:
  {"pr": {"number","merged","head_ref","base_ref","merge_commit","merged_by",
          "merged_at","merged_by_is_bot","maintainer"},
   "gh_view": {...}  (optional: the raw `gh pr view --json` shape, read
                      through pr_from_gh() in place of "pr"),
   "approved_spec": "text" | null,
   "drafts": [{"number", "mergedAt"}]  (find-pr / review-finding)}
"""
import argparse
import base64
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


def merged_by_is_bot(merged_by):
    """True when GitHub's record of the merger is a bot. gh reports a GitHub
    App's login without the `[bot]` suffix (`is_bot` carries it), the REST
    API reports it with the suffix and `type: Bot`; any one of them counts."""
    m = merged_by or {}
    login = str(m.get("login") or "")
    return bool(m.get("is_bot")) or m.get("type") == "Bot" or login.endswith("[bot]")


def pr_from_gh(v):
    """The PR record from the raw `gh pr view --json number,state,headRefName,
    baseRefName,headRefOid,mergeCommit,mergedBy,mergedAt` shape; `maintainer`
    is filled in by the caller."""
    m = v.get("mergedBy") or {}
    return {
        "number": v["number"], "merged": v.get("state") == "MERGED",
        "head_ref": v.get("headRefName"), "base_ref": v.get("baseRefName"),
        "head_sha": v.get("headRefOid"),
        "merge_commit": (v.get("mergeCommit") or {}).get("oid"),
        "merged_by": m.get("login"),
        "merged_by_is_bot": merged_by_is_bot(m),
        "merged_at": v.get("mergedAt"),
        "maintainer": False,
    }


def _repo():
    return os.environ.get("GITHUB_REPOSITORY") or "{owner}/{repo}"


def load_fixture(fixture):
    with open(fixture, encoding="utf-8") as f:
        return json.load(f)


def load_pr(n, spec_dir, fixture):
    """Return (pr dict, approved spec bytes or None)."""
    if fixture:
        d = load_fixture(fixture)
        t = d.get("approved_spec")
        if "gh_view" in d:
            pr = pr_from_gh(d["gh_view"])
            pr["maintainer"] = bool(d.get("maintainer"))
        else:
            pr = d["pr"]
        return pr, (t.encode() if t is not None else None)
    v = json.loads(_gh("pr", "view", str(n), "--json",
                       "number,state,headRefName,baseRefName,headRefOid,mergeCommit,"
                       "mergedBy,mergedAt"))
    pr = pr_from_gh(v)
    login = pr["merged_by"]
    if login and not pr["merged_by_is_bot"]:
        try:
            perm = json.loads(_gh("api", f"repos/{_repo()}/collaborators/{login}/permission"))
            # `permission` is the legacy field and reports the maintain role as
            # write; role_name carries the real role.
            pr["maintainer"] = (perm.get("role_name") or perm.get("permission")) in (
                "admin", "maintain")
        except (subprocess.CalledProcessError, ValueError):
            pr["maintainer"] = False
    # The approved content is the spec.md at the PR's own head commit, read
    # through the API: it needs no git credentials, and the commit outlives a
    # deleted or rebased branch.
    body = None
    if pr.get("head_sha"):
        try:
            obj = json.loads(_gh("api", f"repos/{_repo()}/contents/{spec_dir}/spec.md"
                                 f"?ref={pr['head_sha']}"))
            body = base64.b64decode(obj["content"])
        except (subprocess.CalledProcessError, ValueError, KeyError, TypeError):
            body = None
    return pr, body


def find_merged_draft(slug, a):
    """The number of the most recently merged draft spec PR from
    <draft-prefix><slug> into <spec-prefix><slug>, or None when there is
    none. A failed read raises: the caller must not read it as "none"."""
    head, base = a.draft_prefix + slug, a.spec_prefix + slug
    if a.fixture:
        rows = load_fixture(a.fixture).get("drafts") or []
    else:
        rows = json.loads(_gh("pr", "list", "--state", "merged", "--head", head, "--base", base,
                              "--json", "number,mergedAt", "--limit", "50"))
    rows = [r for r in rows if isinstance(r.get("number"), int) and r.get("mergedAt")]
    if not rows:
        return None
    return max(rows, key=lambda r: r["mergedAt"])["number"]


def slug_of(spec_dir):
    """specs/NNN-x -> NNN-x; P/specs/NNN-x -> P/NNN-x."""
    parts = spec_dir.strip("/").split("/")
    if len(parts) >= 2 and parts[-2] == "specs":
        return "/".join(parts[:-2] + [parts[-1]])
    raise ValueError(f"not a spec directory: {spec_dir}")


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
    dp, sp = a.draft_prefix, a.spec_prefix
    head_ref = str(pr.get("head_ref") or "")
    if not head_ref.startswith(dp):
        why.append("head ref lacks the draft prefix")
    if not str(pr.get("base_ref") or "").startswith(sp):
        why.append("base ref lacks the spec prefix")
    elif head_ref.startswith(dp) and pr.get("base_ref") != sp + head_ref[len(dp):]:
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


def cmd_find_pr(a):
    n = find_merged_draft(a.slug, a)
    if n is None:
        print(f"no merged draft PR from {a.draft_prefix}{a.slug} into {a.spec_prefix}{a.slug}",
              file=sys.stderr)
        return 4
    print(n)
    return 0


def review_finding(v, spec_dir, rnd):
    """The lifecycle review gate's in-scope finding for a verdict that is not
    clear (FR-008, FR-009), or None. The round is in the title, so the
    finding is never deduplicated as "already folded" by a later round: it
    stays open, and the round stays not clean, for as long as the verdict
    does."""
    if CODES[v["state"]] == 0:
        return None
    cur = (v.get("current_sha256") or "unknown")[:12]
    if v["state"] == "changed-open":
        title = f"spec.md changed since approval, no justification covers {cur} (round {rnd})"
        what = ("spec.md differs from the approved version and no approval-justifications.json "
                "entry covers its current content; restore it or add a justification (FR-008).")
        basis = f"{spec_dir}/spec.md"
    else:
        title = f"Approval point is {v['state']}: spec change since approval unknown (round {rnd})"
        what = ("The recorded approval point is missing, unreadable or disagrees with GitHub's "
                "record of the merged draft spec PR (" + "; ".join(v.get("reasons") or []) +
                "); restore it, or a maintainer merges by hand (FR-009).")
        basis = f"{spec_dir}/spec-meta.json"
    return {"title": title[:120], "what": " ".join(what.split()),
            "evidence": {"file_paths": [f"{spec_dir}/spec.md", f"{spec_dir}/spec-meta.json"],
                         "detail": json.dumps(v)},
            "in_scope": True, "failure_class": "silent",
            "silent_description": "the final PR would merge with an unapproved spec change",
            "severity": "important", "security": False,
            "fingerprint_basis": {"file_path": basis,
                                  "gate_or_artifact": "wc_approval_point.py verify (spec 137)"}}


def cmd_review_finding(a):
    """Print a JSON list of zero or one findings. A series lifecycle is one
    whose spec-meta.json says so OR whose draft spec PR GitHub records as
    merged into the feature branch: the branch's own claim alone is not
    trusted, since a stage agent can edit it. A failed GitHub read exits 1
    (the caller treats the round as not completed, never as clean)."""
    try:
        layout = read_meta(a.spec_dir).get("layout")
    except (OSError, ValueError, AttributeError):
        layout = None
    if layout != "series" and find_merged_draft(slug_of(a.spec_dir), a) is None:
        print("[]")
        return 0
    v, _, _ = compute(a)
    f = review_finding(v, a.spec_dir, a.round)
    print(json.dumps([f] if f else []))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("record", "verify", "diff", "find-pr", "review-finding"))
    p.add_argument("--spec-dir")
    p.add_argument("--pr", type=int)
    p.add_argument("--slug")
    p.add_argument("--round", default="?")
    p.add_argument("--spec-prefix", default=SPEC_PREFIX)
    p.add_argument("--draft-prefix", default=DRAFT_PREFIX)
    p.add_argument("--fixture")
    a = p.parse_args(argv)
    if a.command == "find-pr" and not a.slug:
        p.error("find-pr needs --slug")
    if a.command != "find-pr" and not a.spec_dir:
        p.error(f"{a.command} needs --spec-dir")
    if a.command == "record" and a.pr is None and not a.fixture:
        p.error("record needs --pr")
    try:
        return {"record": cmd_record, "verify": cmd_verify, "diff": cmd_diff,
                "find-pr": cmd_find_pr, "review-finding": cmd_review_finding}[a.command](a)
    except Exception as e:  # noqa: BLE001
        print(f"internal error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

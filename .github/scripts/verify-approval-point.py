#!/usr/bin/env python3
"""Gate: wc_approval_point.py behaves per contracts/approval-point.md (spec 137).

Runs every case in fixtures/approval-point/cases.json and fails on any
unexpected state, exit code, or a missing branch (every contract state and exit
code must be exercised). Usage: python3 .github/scripts/verify-approval-point.py
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wc_approval_point  # noqa: E402  (the fixtures' branch prefixes come from the tool)

TOOL = os.path.join(HERE, "wc_approval_point.py")
CASES = os.path.join(HERE, "fixtures", "approval-point", "cases.json")
MC = "a" * 40
BASE_PR = {"number": 7, "merged": True,
           "head_ref": wc_approval_point.DRAFT_PREFIX + "137-x",
           "base_ref": wc_approval_point.SPEC_PREFIX + "137-x",
           "merge_commit": MC, "merged_by": "maint", "merged_at": "2026-01-01T00:00:00Z",
           "merged_by_is_bot": False, "maintainer": True}


def h(t):
    return hashlib.sha256(t.encode()).hexdigest()


def build(d, c):
    pr = dict(BASE_PR, **c.get("pr_edit", {}))
    with open(os.path.join(d, "fx.json"), "w") as f:
        json.dump({"pr": pr, "approved_spec": c.get("approved")}, f)
    cur = c.get("current", c.get("approved") or "")
    with open(os.path.join(d, "spec.md"), "w") as f:
        f.write(cur)
    meta = {"feature": "137"}
    ap = {"spec_sha256": h(c["approved"]) if c.get("approved") is not None else h("gone"),
          "pr": 7, "merge_commit": MC, "merged_by": "maint", "merged_at": BASE_PR["merged_at"]}
    for k, v in c.get("approval_edit", {}).items():
        ap[k] = h(cur) if v == "HASH_OF_CURRENT" else v
    if not c.get("drop_approval") and "preexisting_same" not in c and "preexisting_other" not in c \
            and "approved" in c and "current" in c:
        meta["approval"] = ap
    if c.get("preexisting_same"):
        meta["approval"] = dict(ap, spec_sha256=h(c["approved"]))
    if c.get("preexisting_other"):
        meta["approval"] = dict(ap, merged_by="someone-else")
    with open(os.path.join(d, "spec-meta.json"), "w") as f:
        json.dump(meta, f)
    j = c.get("justify")
    if j:
        e = {"covers_spec_sha256": h(cur) if j == "current" else h("stale"), "text": "why",
             "stage": "implement", "at": "2026-01-02T00:00:00Z"}
        with open(os.path.join(d, "approval-justifications.json"), "w") as f:
            json.dump([e], f)


def run(cmd, c):
    with tempfile.TemporaryDirectory() as d:
        build(d, c)
        args = [sys.executable, "-I", TOOL, cmd, "--spec-dir", d, "--fixture",
                os.path.join(d, "fx.json")]
        return subprocess.run(args, capture_output=True, text=True)


def main():
    cases = json.load(open(CASES))
    bad = []
    seen_states, seen_codes = set(), set()
    for cmd in ("verify", "record", "diff"):
        for c in cases[cmd]:
            r = run(cmd, c)
            ok = r.returncode == c["code"]
            if cmd == "verify":
                try:
                    st = json.loads(r.stdout)["state"]
                except ValueError:
                    st = None
                ok = ok and st == c["expect"]
                seen_states.add(st)
                if "passed" in r.stdout.lower() and r.returncode != 0:
                    ok = False
            if "stdout_has" in c and c["stdout_has"] not in r.stdout:
                ok = False
            seen_codes.add((cmd, r.returncode))
            if not ok:
                bad.append(f"{cmd}/{c['name']}: exit {r.returncode}, stdout={r.stdout[:200]!r}, "
                           f"stderr={r.stderr[:200]!r}")
    want = {"unchanged", "changed-open", "changed-cleared", "unreadable", "disagrees"}
    if seen_states != want:
        bad.append(f"verify states not all exercised: {sorted(want - seen_states)}")
    for need in (("record", 0), ("record", 2), ("record", 3), ("verify", 10), ("verify", 11),
                 ("diff", 11)):
        if need not in seen_codes:
            bad.append(f"exit code never exercised: {need}")
    if bad:
        print("FAIL verify-approval-point")
        print("\n".join(bad))
        return 1
    print("ok: approval-point fixtures behave per contract")
    return 0


if __name__ == "__main__":
    sys.exit(main())

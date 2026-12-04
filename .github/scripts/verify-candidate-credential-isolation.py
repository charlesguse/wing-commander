#!/usr/bin/env python3
"""Gate: candidate code never runs beside a repository write credential
(spec 136, FR-008/FR-010).

Reads `candidate-job-classes.json` (the Job classification register) and, for
each registered workflow, fails when:

  * a candidate job holds a credential route: a `wing-commander-context` /
    app-token step, a `speckit-app-*` secret, a write permission (including
    `id-token: write`), or no job-level `permissions:` block (it would inherit
    the workflow's write grants);
  * a credentialed job starts an agent session (claude-code-action) or
    interpolates a candidate job's output into `run:` text;
  * a job outside the register `needs` a candidate job (unclassified).

Model credentials and container registry credentials are not repository
write credentials and are not flagged. Self-tests run first against
`fixtures/candidate-isolation/gate/*.yml`: each fixture's first line is
`# expect: pass` or `# expect: fail <substring>`, and its register is the
`# register:` JSON on line 2.
"""
import glob
import json
import os
import re
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
CRED_USES = re.compile(r"wing-commander-context|app-token|create-github-app-token")
CRED_SECRET = re.compile(
    r"secrets\.[A-Za-z0-9_-]*(speckit[-_]app|app[-_]id|private[-_]key|app[-_]private)",
    re.IGNORECASE)
AGENT_USES = re.compile(r"claude-code-action")


def _needs(job):
    needs = job.get("needs") or []
    return [needs] if isinstance(needs, str) else list(needs)


def _write_perms(perms):
    if isinstance(perms, str):
        return perms == "write-all"
    return any(v == "write" for v in (perms or {}).values())


def check(doc, register, require_guard=False):
    """register: list of {job, class}. Returns a list of violation strings."""
    jobs = doc.get("jobs") or {}
    classes = {r["job"]: r["class"] for r in register}
    out = []
    for name, cls in classes.items():
        if name not in jobs:
            out.append(f"{name}: registered job not found in the workflow")
    candidates = {n for n, c in classes.items() if c == "candidate"}

    def closure(name, seen=()):
        found = set()
        job = jobs.get(name)
        for dep in _needs(job) if isinstance(job, dict) else []:
            if dep not in seen:
                found.add(dep)
                found |= closure(dep, seen + (name,))
        return found

    for name, job in jobs.items():
        if not isinstance(job, dict):
            continue
        cls = classes.get(name)
        if cls is None:
            if candidates & closure(name):
                out.append(f"{name}: unclassified job depends on a candidate job")
            continue
        steps = job.get("steps") or []
        if require_guard and not str(job.get("if", "")).strip():
            out.append(f"{name}: registered job has no if: guard (unconditional job, FR-009)")
        if cls == "candidate":
            if "permissions" not in job:
                out.append(f"{name}: candidate job has no job-level permissions (inherits write)")
            elif _write_perms(job["permissions"]):
                out.append(f"{name}: candidate job holds a write permission")
            job_level = json.dumps({k: v for k, v in job.items() if k != "steps"})
            if CRED_SECRET.search(job_level) or CRED_USES.search(str(job.get("uses", ""))):
                out.append(f"{name}: candidate job references an App credential at job level")
            for step in steps:
                text = json.dumps(step)
                if CRED_USES.search(str(step.get("uses", ""))):
                    out.append(f"{name}: candidate job has a credential step ({step.get('uses')})")
                if CRED_SECRET.search(text):
                    out.append(f"{name}: candidate job references an App credential secret")
        else:
            for step in steps:
                if AGENT_USES.search(str(step.get("uses", ""))):
                    out.append(f"{name}: credentialed job starts an agent session")
                text = json.dumps({k: step.get(k) for k in ("run", "with") if k in step})
                if re.search(r"toJSON\(\s*needs\s*\)", text, re.IGNORECASE):
                    out.append(f"{name}: whole needs context interpolated into a step (toJSON(needs))")
                for cand in candidates:
                    ce = re.escape(cand)
                    if re.search(r"needs\s*(\.\s*%s\s*\.|\[\s*\\?['\"]%s\\?['\"]\s*\]\s*\.)\s*outputs\b" % (ce, ce), text):
                        out.append(f"{name}: candidate output of {cand} interpolated into run: text")
    return out


def self_test():
    failures = []
    files = sorted(glob.glob(os.path.join(HERE, "fixtures", "candidate-isolation", "gate", "*.yml")))
    if not files:
        return ["no gate fixtures found"]
    for path in files:
        text = open(path, encoding="utf-8").read()
        lines = text.splitlines()
        expect = lines[0].removeprefix("# expect:").strip()
        register = json.loads(lines[1].removeprefix("# register:").strip())
        got = check(yaml.safe_load(text), register, require_guard="guard" in os.path.basename(path))
        base = os.path.basename(path)
        if expect == "pass":
            if got:
                failures.append(f"{base}: expected pass, got {got}")
        else:
            needle = expect.removeprefix("fail").strip()
            if not any(needle in g for g in got):
                failures.append(f"{base}: expected failure containing {needle!r}, got {got}")
    return failures


def main():
    problems = [f"self-test: {m}" for m in self_test()]
    reg = json.load(open(os.path.join(HERE, "candidate-job-classes.json"), encoding="utf-8"))
    by_wf = {}
    for r in reg:
        by_wf.setdefault(r["workflow"], []).append(r)
    for wf, entries in sorted(by_wf.items()):
        path = os.path.join(ROOT, ".github", "workflows", wf)
        doc = yaml.safe_load(open(path, encoding="utf-8"))
        problems += [f"{wf}: {m}" for m in check(doc, entries, require_guard=True)]
    if problems:
        print("\n".join(problems))
        return 1
    print("candidate credential isolation: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

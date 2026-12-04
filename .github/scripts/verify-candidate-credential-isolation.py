#!/usr/bin/env python3
"""Gate: candidate code never runs beside a repository write credential
(spec 136, FR-008/FR-010).

Reads `candidate-job-classes.json` (the Job classification register) and, for
each registered workflow, fails when:

  * a candidate job holds a credential route: a `wing-commander-context` /
    app-token step, a write permission (including `id-token: write`), no
    job-level `permissions:` block (it would inherit the workflow's write
    grants), `secrets: inherit`, or ANY reference to the `secrets` context or
    to `github.token` outside CANDIDATE_CREDENTIAL_ALLOWLIST (FR-008,
    research D6) -- a PAT under any name, `github.token` as GH_TOKEN, or a
    checkout `token:` input fails unless that exact site is allowlisted;
  * a candidate job with no agent session runs a local `uses: ./` action.
    CodeQL counts such a job (no secret beyond the container registry's)
    as unprivileged and reports any `./` action after its checkouts as
    cache poisoning on the schedule trigger (PR #1514's alerts); the result
    envelope's writer runs as `python3 -I ... --write` instead;
  * a credentialed job starts an agent session (claude-code-action) or
    interpolates a candidate job's output into `run:` text or a `with:`
    input; or reads, anywhere else in the job (`env:`, `if:`, `name:`, its
    `outputs:` ...), a candidate output that is not one of that candidate
    job's registered `claim-outputs`, the whole `outputs` object, or
    `toJSON(needs)` / `needs.*`. Both the `needs.job.outputs.x` and the
    bracket (`needs['job'].outputs['x']`) spellings are read (finding 5 of
    PR #1514's round-4 review);
  * a job outside the register `needs` a candidate job (unclassified);
  * the candidate result envelope's shape (a jq program or any other
    object literal opening `schema: 1, ... "run-attempt":`) appears anywhere
    under `.github/workflows/` or `.github/actions/`: its one home is
    `validate_candidate_result.py --write`, beside its reader (CLAUDE.md
    "Shared logic has exactly one home"; it was once pasted into three
    jobs, where a shape change could drift one copy and leave that job's
    every result refused as malformed).

The allowlist holds only model credentials and container registry
credentials (not repository credentials) and the job's own `github.token`,
which a candidate job's mandatory read-only `permissions:` block keeps
read-only, each at the one kind of site it is used at. Anything else fails. Self-tests run first against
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
AGENT_USES = re.compile(r"claude-code-action")

# Every credential reference a candidate job may hold, by site. An entry is
# (job, step selector, location, reference): job "*" is any candidate job; the
# step selector is None for a job-level location, ("uses", regex) or
# ("id", step id) for a step; location is the dotted key path inside the job
# (job level) or the step; reference is the canonical name `secrets.<name>`
# or `github.token`. A reference at any other site fails the gate (FR-008).
CANDIDATE_CREDENTIAL_ALLOWLIST = [
    # Container registry pull credentials: not a repository credential.
    ("*", None, "container.credentials", "secrets.container-registry-username"),
    ("*", None, "container.credentials", "secrets.container-registry-password"),
    # Model credentials for the agent session: not a repository credential.
    ("*", ("uses", r"^anthropics/claude-code-action@"), "with.claude_code_oauth_token",
     "secrets.claude-code-oauth-token"),
    ("*", ("uses", r"^anthropics/claude-code-action@"), "with.anthropic_api_key",
     "secrets.anthropic-api-key"),
    # The job's own token, read-only under the job's mandatory read-only
    # permissions block (checked above): the agent's GitHub client, the
    # pipeline checkout, and prepare-candidate's default-branch lookup, which
    # runs before any candidate code.
    ("*", ("uses", r"^anthropics/claude-code-action@"), "with.github_token", "github.token"),
    ("*", ("uses", r"^actions/checkout@"), "with.token", "github.token"),
    ("prepare-candidate", ("id", "defbranch"), "env.GH_TOKEN", "github.token"),
]

EXPR = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)
SECRETS_REF = re.compile(
    r"\bsecrets\b(?:\s*\.\s*([A-Za-z0-9_-]+)|\s*\[\s*['\"]([^'\"]+)['\"]\s*\])?")
GITHUB_TOKEN_REF = re.compile(r"\bgithub\s*(?:\.\s*token\b|\[\s*['\"]token['\"]\s*\])")


def _leaves(value, path=()):
    """Yield (dotted path, string) for every string leaf under value."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _leaves(v, path + (str(k),))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _leaves(v, path + (str(i),))
    elif isinstance(value, str):
        yield ".".join(path), value


def credential_refs(value, path=()):
    """Yield (location, reference) for every secrets/github.token use.

    Looks inside `${{ }}` expressions, and at `if:` values whole (GitHub
    evaluates a bare `if:` as an expression). A bare `secrets` (for example
    `toJSON(secrets)`) is reported as `secrets` and never allowlisted.
    """
    for loc, text in _leaves(value, path):
        exprs = [m.group(1) for m in EXPR.finditer(text)]
        if loc == "if" or loc.endswith(".if"):
            exprs.append(text)
        for expr in exprs:
            for m in SECRETS_REF.finditer(expr):
                name = m.group(1) or m.group(2)
                yield loc, f"secrets.{name}" if name else "secrets"
            for _ in GITHUB_TOKEN_REF.finditer(expr):
                yield loc, "github.token"


def _allowed(job_name, step, loc, ref):
    for job, sel, where, want in CANDIDATE_CREDENTIAL_ALLOWLIST:
        if job not in ("*", job_name) or where != loc or want.lower() != ref.lower():
            continue
        if sel is None:
            if step is None:
                return True
        elif step is not None:
            kind, val = sel
            if kind == "uses" and re.search(val, str(step.get("uses", ""))):
                return True
            if kind == "id" and step.get("id") == val:
                return True
    return False


def _needs(job):
    needs = job.get("needs") or []
    return [needs] if isinstance(needs, str) else list(needs)


def _write_perms(perms):
    if isinstance(perms, str):
        return perms == "write-all"
    return any(v == "write" for v in (perms or {}).values())


# A reference to a job's outputs, dot or bracket spelled at each level; the
# output name is absent when the whole `outputs` object is read. GitHub
# matches context property names case-insensitively.
_NAME = r"""(?:\.\s*([A-Za-z0-9_-]+)|\[\s*['"]([^'"]+)['"]\s*\])"""
NEEDS_OUTPUT = re.compile(
    r"\bneeds\s*" + _NAME + r"""\s*(?:\.\s*outputs\b|\[\s*['"]outputs['"]\s*\])"""
    r"(?:\s*" + _NAME + r")?", re.IGNORECASE)
WHOLE_NEEDS = re.compile(r"toJSON\(\s*needs\s*\)|\bneeds\s*\.\s*\*", re.IGNORECASE)
# Keys whose text is interpolated into a command or an action's input: no
# candidate output may appear there, claim or not.
TEXT_KEYS = ("run", "with")


def candidate_output_refs(value, candidates):
    """Yield (top-level key, candidate job, output name or None) for each
    reference to a candidate job's outputs under value."""
    lower = {c.lower(): c for c in candidates}
    for loc, text in _leaves(value):
        top = loc.split(".", 1)[0]
        for m in NEEDS_OUTPUT.finditer(text):
            job = lower.get((m.group(1) or m.group(2)).lower())
            if job:
                yield top, job, m.group(3) or m.group(4)


def check(doc, register, require_guard=False):
    """register: list of {job, class, claim-outputs?}. Returns a list of
    violation strings."""
    jobs = doc.get("jobs") or {}
    classes = {r["job"]: r["class"] for r in register}
    claims = {r["job"]: {o.lower() for o in r.get("claim-outputs", [])} for r in register}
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
            if CRED_USES.search(str(job.get("uses", ""))):
                out.append(f"{name}: candidate job calls a credential workflow at job level")
            if job.get("secrets") == "inherit":
                out.append(f"{name}: candidate job inherits every secret at job level (secrets: inherit)")
            job_level = {k: v for k, v in job.items() if k != "steps"}
            for loc, ref in credential_refs(job_level):
                if not _allowed(name, None, loc, ref):
                    out.append(f"{name}: candidate job references a credential at job level "
                               f"outside the allowlist ({ref} at {loc})")
            for i, step in enumerate(steps):
                if not isinstance(step, dict):
                    continue
                if CRED_USES.search(str(step.get("uses", ""))):
                    out.append(f"{name}: candidate job has a credential step ({step.get('uses')})")
                for loc, ref in credential_refs(step):
                    if not _allowed(name, step, loc, ref):
                        out.append(f"{name}: candidate job step {i} references a credential "
                                   f"outside the allowlist ({ref} at {loc})")
            if not any(AGENT_USES.search(str(s.get("uses", ""))) for s in steps
                       if isinstance(s, dict)):
                for i, step in enumerate(steps):
                    if isinstance(step, dict) and str(step.get("uses", "")).startswith("./"):
                        out.append(f"{name}: candidate job with no agent session runs a local "
                                   f"action ({step.get('uses')}) at step {i}; run pipeline code "
                                   f"with `python3 -I` after the candidate's last step instead")
        else:
            sites = [("job level", {k: v for k, v in job.items() if k != "steps"})]
            for i, step in enumerate(steps):
                if isinstance(step, dict):
                    if AGENT_USES.search(str(step.get("uses", ""))):
                        out.append(f"{name}: credentialed job starts an agent session")
                    sites.append((f"step {i}", step))
            for where, value in sites:
                if any(WHOLE_NEEDS.search(t) for _, t in _leaves(value)):
                    out.append(f"{name}: whole needs context read at {where} "
                               f"(toJSON(needs) or needs.*)")
                for top, cand, output in candidate_output_refs(value, candidates):
                    if top in TEXT_KEYS:
                        out.append(f"{name}: candidate output of {cand} interpolated into "
                                   f"run: text or a with: input at {where}")
                    elif output is None:
                        out.append(f"{name}: whole outputs object of candidate job {cand} "
                                   f"read at {where} ({top}:)")
                    elif output.lower() not in claims.get(cand, set()):
                        out.append(f"{name}: candidate output {cand}.{output} is not a "
                                   f"registered claim output, read at {where} ({top}:)")
    return out


ENVELOPE_HOME = ".github/scripts/validate_candidate_result.py"
# The envelope object's opening, as any jq spelling of it must write it:
# `schema: 1` and a `run-attempt` key in one object literal.
ENVELOPE_JQ = re.compile(r"""schema["']?\s*:\s*1\s*,[^}]{0,300}?["']run-attempt["']\s*:""")
ENVELOPE_SELF_TEST = [
    ("""jq -n '{schema: 1, kind: "verify", "run-id": $run, "run-attempt": $attempt}'""", True),
    ("""jq -n '{"schema": 1, "kind": $k, "run-id": $r, "run-attempt": $a}'""", True),
    ("python3 -I .wing-commander-pipeline/.github/scripts/validate_candidate_result.py "
     "--write --kind verify --version \"$CANDIDATE\" --outcome pass --payload \"$P\"", False),
    ("""jq -n '{schema: 2, attempt: $a}'""", False),
]


def envelope_writer_copies(root):
    """Paths, relative to root, that carry the envelope's jq outside its home."""
    found = []
    for base in (".github/workflows", ".github/actions"):
        for dirpath, _dirs, files in os.walk(os.path.join(root, base)):
            for f in sorted(files):
                path = os.path.join(dirpath, f)
                rel = os.path.relpath(path, root)
                if rel == ENVELOPE_HOME:
                    continue
                try:
                    text = open(path, encoding="utf-8").read()
                except (OSError, UnicodeDecodeError):
                    continue
                if ENVELOPE_JQ.search(text):
                    found.append(rel)
    return sorted(found)


def self_test():
    failures = []
    for text, want in ENVELOPE_SELF_TEST:
        if bool(ENVELOPE_JQ.search(text)) != want:
            failures.append(f"envelope single-home pattern: {text!r} should "
                            f"{'match' if want else 'not match'}")
    if not ENVELOPE_JQ.search(open(os.path.join(ROOT, ENVELOPE_HOME), encoding="utf-8").read()):
        failures.append(f"envelope single-home pattern does not match its home {ENVELOPE_HOME}")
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
    problems += [f"{rel}: carries the candidate result envelope's shape; write it "
                 f"with `python3 -I {ENVELOPE_HOME} --write` instead"
                 for rel in envelope_writer_copies(ROOT)]
    if problems:
        print("\n".join(problems))
        return 1
    print("candidate credential isolation: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

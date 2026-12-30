#!/usr/bin/env python3
"""Gate 49: no published stage lifts free prose into a job-level output.

WHY THIS EXISTS (issue #287)
----------------------------
pr-conversation.yml carried every classified review leg — including the
drafted tasks.md prose — through the `classifications` job output of
`classify-and-announce`, and `act`'s matrix was built from it. The runner
checks every JOB output at job completion and, if any substring of the
value would be redacted by its secret masker, drops the WHOLE output
("Skip output '<name>' since it may contain secret"). The masker redacts
more than configured secrets: it also redacts any key=value token whose key
is one of two well-known credential words (the p-word and its three-letter
abbreviation, case-insensitive), whether or not a secret matches. A drafted
task that quoted a shell line from the repository assigning such a variable
therefore emptied the output, the matrix job was skipped, no leg folded, and
the stage reported success. Four review folds on one final PR were lost
that way before anyone noticed.

The structural fix is that a job output must never carry text a human or a
model wrote, or text copied out of the repository: those bodies now travel
in a workflow artifact, and the job output carries only a projection of
synthesized identifiers. This gate is what keeps that true after the next
edit.

THE RULE, PRAGMATICALLY
-----------------------
For every published stage (wc_published_stages), every job-level
`outputs:` entry, and every `steps.<id>.outputs.<name>` reference inside
its value: the producing step must not be PROSE-TAINTED, unless the output
carries a VERIFIED prose-free declaration.

A step is prose-tainted when any of these hold:

  (a) it is an agent step — `uses:` names `claude-code-action` — so its
      outputs and its transcript are model-authored; or it `uses:` a local
      composite under .github/actions (by either checkout path) whose
      action.yml declares an OUTPUT whose description contains the phrase
      "free-text" (case-insensitive) — wing-commander-agent-verdict's
      `reason` ("Free-text explanation of the verdict", which can quote the
      transcript) is the shipped instance, and that phrase is the marker a
      composite author uses to say "this value is prose";
  (b) its `run:`, `env:` or `with:` text references a taint SOURCE:
        - the agent transcript file, claude-execution-output.json;
        - a request-text input (`inputs.<x>` whose name ends in body, hunk,
          text, message or prompt);
        - an event body (`github.event.{comment,review,issue,
          pull_request,discussion}.body`, or a `diff_hunk`);
  (c) it references `steps.<t>.outputs` of an earlier prose-tainted step;
  (d) it names a same-job scratch file an earlier prose-tainted step also
      names — `$RUNNER_TEMP/<f>`, `${{ runner.temp }}/<f>` or
      `/tmp/wing-commander/<f>`, keyed on the first path component — which
      is how a transcript's structured result reaches a later step here
      (schema-check writes classifications-raw.json, confirm reads it);
  (e) it is an `actions/download-artifact` step whose `with.name` matches an
      artifact an `actions/upload-artifact` step in a prose-tainted step of
      the same file uploaded, in any job of the file. A `${{ ... }}` in
      either name is a wildcard, as is a `pattern:` glob (a whole `[...]`,
      `{...}` or extglob group is one wildcard, a glob with any `(` or `\`
      is a wildcard as a whole; a leading `!` negation
      matches any tainted upload); a download with
      no `name:` (every artifact) or with `artifact-ids:` matches any
      tainted upload.

Taint is propagated forward through a job's steps in order, so the shape
that bit — agent step -> transcript -> raw JSON file -> confirm step ->
job output — is caught at the confirm step's output.

Deliberately NOT modelled (say so rather than pretend): text fetched with
`gh api`/`gh pr view`/`gh issue view` (comment bodies are human-authored
too), and repository files read directly with `cat`/`jq` from the checkout.
Widening the sources to those flags nearly every identity-resolution step
in the fleet (spec-meta.json reads, PR head refs) for outputs that are
numbers and branch names. Composites are otherwise OPAQUE: beyond the
free-text output marker in (a), a composite's own steps are not scanned,
so a composite that reads the transcript but describes its outputs
without that phrase (wing-commander-metrics-summary's cost line,
wing-commander-preflight's "One-sentence reason") does not taint its
caller — a composite author who adds a prose output must say "free-text"
in its description for this gate to see it. The declaration mechanism
below is how a future output that genuinely needs one of those sources
says so verifiably.

VERIFIED DECLARATIONS
---------------------
A tainted step may still feed a job output when the output line is
immediately preceded by a comment line of the form

    # prose-free: <shape>

and the gate can verify the shape against the step's own `run:` text.
Three shapes exist; anything else is a failure, not an exemption:

  map({k1, "k2", ...})   (or map(select(.category == "x") | {...}), which
                          only drops legs) the `<name>=` write line must apply exactly this jq
                          program (`jq [-flags] 'map({...})'`), and every
                          key must be in PROSE_FREE_KEYS below — identifiers
                          the workflow synthesizes or copies from a declared
                          input, never from a person or a model.
  length                  the `<name>=` write line must apply exactly
                          `jq [-flags] 'length'` — a count.
  literal                 every `<name>=` write line is literal text plus
                          `$VAR`/`${VAR}` references, each of which is either
                          a runner-provided GITHUB_*/RUNNER_* variable or a
                          step `env:` entry whose expression names no taint
                          source and no prose-tainted step.

A declaration whose shape the run: text does not bear is reported as its
own failure, so the comment can never drift into a lie.

TWIN STEPS
----------
An artifact-loading step that replaces a prose output sits FIRST in its
job, before the checkouts, so a missing body fails the leg before any
write — which a local composite cannot do, since it needs the pipeline
checkout first. So the same run: text lives in two jobs of one file
(watchdog.yml's triage and act), and TWIN_STEPS is the check that keeps
the copies from drifting: run:, env: and shell: must be identical.

REGISTERED EXCEPTIONS
---------------------
EXCEPTIONS below names (file, job, output) triples that are flagged today
and pre-date this gate. Each is reported as a warning with its reason, and
the gate FAILS if an entry stops being flagged — a stale exception is a
rule that has silently widened (Gate 7's precedent for the pr-conversation
act binding). Fixing one means deleting its entry in the same change.

USAGE
-----
    python3 .github/scripts/verify-job-outputs-prose-free.py
    python3 .github/scripts/verify-job-outputs-prose-free.py --self-test
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wc_published_stages import published_stages  # noqa: E402

# Keys a `map({...})` projection may carry into a job output. Every entry
# is a value the workflow itself synthesizes (`leg-<index>`; watchdog's
# zero-based `index`, which its read-back step assigns with
# `to_entries | map(.value + {index: .key})`, overwriting anything the
# model emitted under that name) or copies from a declared workflow_call
# input (an adopter's environment name) — nothing a person typed into a
# comment or a model drafted.
PROSE_FREE_KEYS = {"id", "confirm-environment", "index"}

# (file, job, output) -> why it is tolerated. See REGISTERED EXCEPTIONS.
# Every output named here pre-dates this gate (verify's two were first
# flagged when #736's artifact carried e2e-stage's taint into that job
# under rule (e)). There used to be two groups. PROSE: the
# value really could carry model-authored text, #287's defect class
# waiting to recur. Each got the artifact treatment in its own change
# (#309 for watchdog's findings and implement's
# final-reason/agent-final-message, #736 for auto-update-spec-kit's
# e2e-stage failure-detail), so none remain; a new one gets that
# treatment, not an entry here. ENUM: the value is a fixed token or boolean the step chose, computed from
# a tainted read; a masked substring there is implausible, but the rule
# cannot tell an enum write from a prose write without shell dataflow, and
# a declaration shape for "one of these literals" does not exist yet.
EXCEPTIONS = {
    # ENUM
    # e2e-agent's since the owner's 2026-12-01 decision moved the read-back
    # there; e2e-stage relays it for verify.
    (".github/workflows/auto-update-spec-kit.yml", "e2e-agent", "passed"):
        "ENUM: true/false chosen by the read-back step, which consumes the "
        "agent verdict's free-text reason.",
    (".github/workflows/auto-update-spec-kit.yml", "verify", "passed"):
        "ENUM: true/false chosen by the combine step, which also folds in "
        "the e2e-stage-diagnostics artifact's detail.",
    (".github/workflows/auto-update-spec-kit.yml", "verify", "tier"):
        "ENUM: lightweight / lightweight+end-to-end, from the release type.",
    (".github/workflows/implement.yml", "implement-finish", "final-ok"):
        "ENUM: true/false chosen by the consolidate step.",
    (".github/workflows/implement.yml", "implement-finish", "final-tier"):
        "ENUM: a model name copied from an input or a step output.",
    (".github/workflows/implement.yml", "implement-finish", "converged"):
        "ENUM: true/false chosen by the consolidate step.",
    # specs/145-contain-implement-retry-chain: each agent's verdict, lifted
    # for implement-publish and implement-finish; the prose reason stays in
    # the agent job's log.
    (".github/workflows/implement.yml", "implement", "verdict"):
        "ENUM: healthy / exhausted / the composite's other verdict words.",
    (".github/workflows/implement.yml", "implement", "reported-turns"):
        "COUNT: a turn number, or empty.",
    (".github/workflows/implement.yml", "implement", "counted-turns"):
        "COUNT: a turn number, or empty.",
    (".github/workflows/implement.yml", "implement", "over-budget"):
        "ENUM: true/false.",
    (".github/workflows/implement.yml", "implement-retry", "verdict"):
        "ENUM: healthy / exhausted / the composite's other verdict words.",
    (".github/workflows/implement.yml", "implement-retry", "reported-turns"):
        "COUNT: a turn number, or empty.",
    (".github/workflows/implement.yml", "implement-retry", "counted-turns"):
        "COUNT: a turn number, or empty.",
    (".github/workflows/implement.yml", "implement-retry", "over-budget"):
        "ENUM: true/false.",
    # specs/133-post-agent-gate-verdict: the flags the post-agent gate job's
    # `if:` and implement-dispatch read, each a bare true/false.
    (".github/workflows/implement.yml", "implement-finish", "tasks-converged"):
        "ENUM: true/false chosen by the consolidate step.",
    (".github/workflows/implement.yml", "implement-finish", "handoff"):
        "ENUM: true/false chosen by the consolidate step.",
    (".github/workflows/implement.yml", "implement-finish", "routed"):
        "ENUM: true/false chosen by the consolidate step.",
    (".github/workflows/implement.yml", "implement-finish", "truncated"):
        "ENUM: true/false chosen by the consolidate step.",
    (".github/workflows/watchdog.yml", "diagnose", "outcome"):
        "ENUM: diagnose-failed / passed-inspection / findings.",
    (".github/workflows/auto-update-spec-kit.yml", "evaluate-path", "outcome"):
        "ENUM: guard-skip / clean-bump / the read-back decision token.",
    (".github/workflows/auto-update-spec-kit.yml", "comment-reply", "resumed"):
        "ENUM: the literal true, written after the decision is recorded.",
}

# (file, step name, job ids) whose steps must be byte-identical. See
# TWIN STEPS. Checked only when the file is in the published stage set
# of the root being scanned, so fixture roots are not asked to carry it.
TWIN_STEPS = [
    (".github/workflows/watchdog.yml", "Load this finding", ("triage", "act")),
]

AGENT_USES = re.compile(r"claude-code-action")
# A local composite, by either checkout path this repo uses:
# `./.github/actions/<name>` or `./.wing-commander-pipeline/.github/actions/<name>`.
LOCAL_COMPOSITE = re.compile(r"\.github/actions/([\w-]+)/?$")
FREE_TEXT_MARK = re.compile(r"free-text", re.IGNORECASE)
SOURCE_PATTERNS = [
    re.compile(r"claude-execution-output\.json"),
    re.compile(r"\binputs\.[\w-]*(?:body|hunk|text|message|prompt)\b"),
    re.compile(r"\bgithub\.event\.(?:comment|review|issue|pull_request|"
               r"discussion)\.(?:body|diff_hunk)\b"),
]
FILE_TOKEN = re.compile(
    r"(?:\$RUNNER_TEMP|\$\{RUNNER_TEMP\}|\$\{\{\s*runner\.temp\s*\}\}"
    r"|/tmp/wing-commander)/([\w.-]+)")
STEP_OUTPUT_REF = re.compile(r"\bsteps\.([\w-]+)\.outputs\.([\w-]+)")
DECLARATION = re.compile(r"^\s*#\s*prose-free:\s*(.+?)\s*\.?\s*$")
# An optional `select(.category == "...") | ` in front only drops legs: the
# value it tests is never written.
MAP_SHAPE = re.compile(
    r'^map\((?:select\(\.category [!=]= "[\w-]+"\) \| )?\{([^{}]*)\}\)$')
VAR_REF = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")


def _rel(path):
    out = path.replace(os.sep, "/")
    while out.startswith("./"):
        out = out[2:]
    return out


def _text(value):
    """Flatten a step's run/env/with into one searchable string."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _step_text(step):
    return "\n".join(_text(step.get(k)) for k in ("run", "env", "with"))


def composite_declares_prose(uses, root="."):
    """Rule (a), composite half: does the local composite `uses` names
    declare an output whose description says "free-text"? A composite that
    cannot be found under root is opaque and reads as not tainted — the
    docstring says so — rather than failing every workflow that pins a
    composite this checkout does not carry."""
    m = LOCAL_COMPOSITE.search(str(uses or ""))
    if not m:
        return False
    path = os.path.join(root, ".github", "actions", m.group(1), "action.yml")
    try:
        with open(path, encoding="utf-8") as fh:
            action = yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return False
    for out in ((action.get("outputs") or {}).values()):
        if FREE_TEXT_MARK.search(str((out or {}).get("description") or "")):
            return True
    return False


# Rule (e) on a name that is not one literal string. `${{ ... }}` (a matrix
# index, strategy.job-index) is unknown until the run, so it reads as a
# wildcard that can stand for any text; so does a download `pattern:` glob
# metacharacter. A whole `[...]` class, `{...}` brace set or `?(...)`-style
# extglob group is one wildcard, not letters that must appear literally, and
# a leading `!` negates the pattern, so it reads every artifact (code review
# of #951). Extglob groups nest and `\` escapes the next character, which a
# flat regex cannot follow, so a glob carrying either `(` or `\` is one
# wildcard as a whole (code review of #951). A tainted upload and a
# download whose names can denote the same string share taint. This
# over-taints rather than letting an expression name carry prose past the
# gate unseen (code review of #943).
EXPR = re.compile(r"\$\{\{.*?\}\}", re.DOTALL)
GLOB_META = re.compile(r"[?*+@!]?\([^)]*\)?|\[[^\]]*\]?|\{[^}]*\}?|[*?\]}]")
# actions/upload-artifact's own default when `with.name` is absent.
DEFAULT_ARTIFACT_NAME = "artifact"


def _name_template(name, glob=False):
    """-> the name as a tuple of literal characters and None wildcards."""
    out = []
    for i, part in enumerate(EXPR.split(name)):
        if i:
            out.append(None)
        if glob and ("(" in part or "\\" in part):
            out.append(None)
        elif glob:
            for chunk_i, chunk in enumerate(GLOB_META.split(part)):
                if chunk_i:
                    out.append(None)
                out.extend(chunk)
        else:
            out.extend(part)
    return tuple(out)


def _templates_overlap(a, b):
    """Can wildcard templates a and b (None matches any run of characters,
    empty included) denote the same string?"""
    memo = {}

    def go(i, j):
        if (i, j) in memo:
            return memo[(i, j)]
        if i == len(a) and j == len(b):
            res = True
        elif i < len(a) and a[i] is None:
            res = go(i + 1, j) or (j < len(b) and go(i, j + 1))
        elif j < len(b) and b[j] is None:
            res = go(i, j + 1) or (i < len(a) and go(i + 1, j))
        elif i < len(a) and j < len(b):
            res = a[i] == b[j] and go(i + 1, j + 1)
        else:
            res = False
        memo[(i, j)] = res
        return res
    return go(0, 0)


def _download_reads_tainted(step, tainted_artifacts):
    """Rule (e): does this download step fetch any tainted artifact? With no
    `name:` the action downloads every artifact of the run (or those a
    `pattern:` glob selects), and `artifact-ids:` cannot be matched to an
    upload statically, so both read any tainted artifact."""
    if not tainted_artifacts:
        return False
    w = step.get("with") or {}
    name = str(w.get("name") or "")
    if name:
        want = _name_template(name)
    elif w.get("artifact-ids"):
        return True
    elif w.get("pattern"):
        if str(w["pattern"]).lstrip().startswith("!"):
            return True  # a negated glob selects everything it does not exclude.
        want = _name_template(str(w["pattern"]), glob=True)
    else:
        return True
    return any(_templates_overlap(want, t) for t in tainted_artifacts)


def taint_jobs(wf, root="."):
    """-> {job_id: {step_id_or_index: bool tainted}}, following the
    docstring's rules (a)-(e). A download can sit in a job listed before
    its upload's, so the jobs are re-walked until the tainted-artifact set
    stops growing."""
    tainted_artifacts = set()
    while True:
        before = set(tainted_artifacts)
        result = _taint_pass(wf, root, tainted_artifacts)
        if tainted_artifacts == before:
            return result


def _taint_pass(wf, root, tainted_artifacts):
    result = {}
    for job_id, job in (wf.get("jobs") or {}).items():
        tainted_ids = set()
        tainted_files = set()
        per_step = {}
        for idx, step in enumerate((job or {}).get("steps") or []):
            step = step or {}
            sid = step.get("id") or f"#{idx}"
            text = _step_text(step)
            uses = str(step.get("uses") or "")
            tainted = False
            if AGENT_USES.search(uses) or composite_declares_prose(uses, root):
                tainted = True
            if any(p.search(text) for p in SOURCE_PATTERNS):
                tainted = True
            for ref_id, _ in STEP_OUTPUT_REF.findall(text):
                if ref_id in tainted_ids:
                    tainted = True
            files = set(FILE_TOKEN.findall(text))
            if files & tainted_files:
                tainted = True
            if uses.startswith("actions/download-artifact"):
                if _download_reads_tainted(step, tainted_artifacts):
                    tainted = True
            if tainted:
                tainted_ids.add(sid)
                tainted_files |= files
                if uses.startswith("actions/upload-artifact"):
                    tainted_artifacts.add(_name_template(
                        str((step.get("with") or {}).get("name")
                            or DEFAULT_ARTIFACT_NAME)))
            per_step[sid] = tainted
        result[job_id] = per_step
    return result


def _steps_by_id(job):
    out = {}
    for step in (job or {}).get("steps") or []:
        if (step or {}).get("id"):
            out[step["id"]] = step
    return out


def _declaration_for(raw_lines, name, sid, oname):
    """The `# prose-free:` shape declared directly above the job-output line
    `<name>: ${{ ... steps.<sid>.outputs.<oname> ... }}`, or None."""
    line_re = re.compile(
        r"^\s*" + re.escape(name) + r":\s*\$\{\{.*\bsteps\."
        + re.escape(sid) + r"\.outputs\." + re.escape(oname) + r"\b.*\}\}\s*$")
    for i, line in enumerate(raw_lines):
        if not line_re.match(line):
            continue
        j = i - 1
        while j >= 0 and raw_lines[j].strip().startswith("#"):
            m = DECLARATION.match(raw_lines[j])
            if m:
                return m.group(1)
            j -= 1
        return None
    return None


def _write_lines(run_text, oname):
    """Every non-comment run: line that writes `<oname>=` to an output."""
    pat = re.compile(r"(?:echo|printf)\s+[\"']?" + re.escape(oname) + r"=")
    return [l for l in run_text.splitlines()
            if not l.lstrip().startswith("#") and pat.search(l)]


def _env_is_clean(expr, tainted_ids):
    text = str(expr)
    if any(p.search(text) for p in SOURCE_PATTERNS):
        return False
    return not any(ref in tainted_ids
                   for ref, _ in STEP_OUTPUT_REF.findall(text))


def verify_declaration(decl, step, oname, tainted_ids):
    """-> None when the run: text bears the declared shape, else a reason."""
    run_text = str(step.get("run") or "")
    lines = _write_lines(run_text, oname)
    if not lines:
        return (f"no run: line writes '{oname}=' in step "
                f"{step.get('id')!r}, so the declaration verifies nothing")
    m = MAP_SHAPE.match(decl)
    if m:
        keys = [k.strip().strip("\"'") for k in m.group(1).split(",")
                if k.strip()]
        bad = [k for k in keys if k not in PROSE_FREE_KEYS]
        if bad or not keys:
            return (f"projection key(s) {bad or keys!r} are not in "
                    f"PROSE_FREE_KEYS {sorted(PROSE_FREE_KEYS)!r}")
        prog = re.compile(r"\bjq(?:\s+-\w+)*\s+'" + re.escape(decl) + r"'")
        if not all(prog.search(l) for l in lines):
            return (f"the '{oname}=' write line does not apply exactly "
                    f"jq '{decl}'")
        return None
    if decl == "length":
        prog = re.compile(r"\bjq(?:\s+-\w+)*\s+'length'")
        if not all(prog.search(l) for l in lines):
            return f"the '{oname}=' write line does not apply exactly jq 'length'"
        return None
    if decl == "literal":
        env = step.get("env") or {}
        for line in lines:
            value = line.split(oname + "=", 1)[1]
            value = re.sub(r"\s*>>\s*\"?\$GITHUB_OUTPUT\"?\s*$", "", value)
            value = value.rstrip().rstrip("\"'")
            if "$(" in value or "`" in value:
                return (f"the '{oname}=' write line embeds a command "
                        f"substitution: {line.strip()!r}")
            for var in VAR_REF.findall(value):
                if var.startswith(("GITHUB_", "RUNNER_")):
                    continue
                if var not in env:
                    return (f"'{oname}=' references ${var}, which is not a "
                            f"step env: entry (a shell-computed value is "
                            f"not literal)")
                if not _env_is_clean(env[var], tainted_ids):
                    return (f"'{oname}=' references ${var}, whose env: "
                            f"expression names a taint source or a "
                            f"prose-tainted step")
        return None
    return f"unknown declaration shape {decl!r}"


def twin_step_failures(root=".", stages=None):
    """-> failures for TWIN_STEPS entries whose copies differ."""
    out = []
    stages = set(published_stages(root) if stages is None else stages)
    for rel, name, jobs in TWIN_STEPS:
        if rel not in stages:
            continue
        path = os.path.join(root, rel) if root != "." else rel
        with open(path, encoding="utf-8") as fh:
            wf = yaml.safe_load(fh) or {}
        copies = {}
        for job_id in jobs:
            job = (wf.get("jobs") or {}).get(job_id) or {}
            hits = [s for s in (job.get("steps") or [])
                    if (s or {}).get("name") == name]
            if len(hits) != 1:
                out.append(f"{rel}: job {job_id!r} has {len(hits)} step(s) "
                           f"named {name!r}; TWIN_STEPS expects exactly one")
                continue
            copies[job_id] = repr((hits[0].get("run"), hits[0].get("env"),
                                   hits[0].get("shell")))
        if len(copies) == len(jobs) and len(set(copies.values())) > 1:
            out.append(f"{rel}: the {name!r} steps in jobs {list(jobs)} "
                       f"have drifted apart (run:/env:/shell: differ). They "
                       f"read one artifact under one contract and must stay "
                       f"byte-identical — change both or neither.")
    return out


def scan(root=".", exceptions=None):
    """-> (failures, warnings). Each is a list of strings."""
    exceptions = EXCEPTIONS if exceptions is None else exceptions
    failures, warnings = [], []
    seen_exceptions = set()
    stages = published_stages(root)
    if not stages:
        return (["no workflow declares on.workflow_call — the derivation "
                 "is broken or the stages moved; refusing to pass by "
                 "checking nothing"], warnings)
    for rel in stages:
        path = os.path.join(root, rel) if root != "." else rel
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
        raw_lines = raw.splitlines()
        wf = yaml.safe_load(raw) or {}
        taints = taint_jobs(wf, root)
        for job_id, job in (wf.get("jobs") or {}).items():
            steps = _steps_by_id(job)
            tainted_ids = {s for s, t in taints.get(job_id, {}).items() if t}
            for name, value in ((job or {}).get("outputs") or {}).items():
                for sid, oname in STEP_OUTPUT_REF.findall(str(value)):
                    if sid not in tainted_ids:
                        continue
                    step = steps.get(sid, {})
                    decl = _declaration_for(raw_lines, name, sid, oname)
                    key = (_rel(rel), job_id, name)
                    if decl is None:
                        msg = (f"{key[0]}: job {job_id!r} output {name!r} is "
                               f"fed from steps.{sid}.outputs.{oname}, and "
                               f"step {sid!r} is prose-tainted (it reads "
                               f"model-, human- or repository-authored "
                               f"text). A masked substring anywhere in the "
                               f"value makes the runner drop the whole "
                               f"output silently (#287). Carry the bodies "
                               f"in an artifact and lift only a "
                               f"`# prose-free:` projection.")
                        if key in exceptions:
                            seen_exceptions.add(key)
                            warnings.append(f"{msg} [registered exception: "
                                            f"{exceptions[key]}]")
                        else:
                            failures.append(msg)
                        continue
                    why = verify_declaration(decl, step, oname, tainted_ids)
                    if why:
                        failures.append(
                            f"{key[0]}: job {job_id!r} output {name!r} "
                            f"declares `prose-free: {decl}` but the run: "
                            f"text does not bear it — {why}. A declaration "
                            f"the code does not honour is worse than none.")
    failures += twin_step_failures(root, stages)
    for key, reason in exceptions.items():
        if key not in seen_exceptions:
            failures.append(
                f"stale EXCEPTIONS entry {key!r} ({reason}) — it is no "
                f"longer flagged, so either it was fixed (delete the entry "
                f"in the same change) or the rule has silently narrowed.")
    return failures, warnings


# ------------------------------------------------------------ self-test

STAGE_HEAD = """\
name: fixture
on:
  workflow_call:
    inputs:
      body:
        type: string
        required: true
jobs:
"""

# The shape that bit: agent -> transcript -> raw JSON file -> confirm step
# -> job output.
FIXTURE_SHIPPED_SHAPE = STAGE_HEAD + """\
  classify:
    runs-on: ubuntu-latest
    outputs:
      classifications: ${{ steps.confirm.outputs.classifications }}
    steps:
      - id: agent
        uses: anthropics/claude-code-action@v1
      - id: schema-check
        run: |
          jq -c '.classifications' "$RUNNER_TEMP/claude-execution-output.json" > "$RUNNER_TEMP/classifications-raw.json"
      - id: confirm
        run: |
          result=$(jq -c 'map(. + {id: "x"})' "$RUNNER_TEMP/classifications-raw.json")
          echo "classifications=$result" >> "$GITHUB_OUTPUT"
"""

FIXTURE_DIRECT_AGENT = STAGE_HEAD + """\
  j:
    runs-on: ubuntu-latest
    outputs:
      summary: ${{ steps.agent.outputs.result }}
    steps:
      - id: agent
        uses: anthropics/claude-code-action@v1
"""

FIXTURE_INPUT_BODY = STAGE_HEAD + """\
  j:
    runs-on: ubuntu-latest
    outputs:
      echoed: ${{ steps.stage.outputs.echoed }}
    steps:
      - id: stage
        env:
          BODY: ${{ inputs.body }}
        run: echo "echoed=$BODY" >> "$GITHUB_OUTPUT"
"""

FIXTURE_UNTAINTED = STAGE_HEAD + """\
  j:
    runs-on: ubuntu-latest
    outputs:
      spec-dir: ${{ steps.identity.outputs.spec-dir }}
    steps:
      - id: identity
        run: echo "spec-dir=specs/001-x" >> "$GITHUB_OUTPUT"
"""


def _declared_fixture(decl_line, keys_program, program_used=None):
    program_used = program_used or keys_program
    return STAGE_HEAD + f"""\
  classify:
    runs-on: ubuntu-latest
    outputs:
{decl_line}      legs: ${{{{ steps.confirm.outputs.legs }}}}
      # prose-free: length
      leg-count: ${{{{ steps.confirm.outputs.leg-count }}}}
      # prose-free: literal
      group: ${{{{ steps.confirm.outputs.group }}}}
    steps:
      - id: agent
        uses: anthropics/claude-code-action@v1
      - id: confirm
        env:
          PR_NUMBER: ${{{{ inputs.pr-number }}}}
        run: |
          result=$(jq -c '.classifications' "$RUNNER_TEMP/claude-execution-output.json")
          echo "legs=$(printf '%s' "$result" | jq -c '{program_used}')" >> "$GITHUB_OUTPUT"
          echo "leg-count=$(printf '%s' "$result" | jq 'length')" >> "$GITHUB_OUTPUT"
          echo "group=stop-pr-${{PR_NUMBER}}" >> "$GITHUB_OUTPUT"
"""


FIXTURE_DECLARED_OK = _declared_fixture(
    '      # prose-free: map({id, "confirm-environment"})\n',
    'map({id, "confirm-environment"})')
FIXTURE_DECLARED_BAD_KEY = _declared_fixture(
    '      # prose-free: map({id, summary})\n', 'map({id, summary})')
_SELECT = 'map(select(.category != "stop") | {%s})'
FIXTURE_DECLARED_SELECT_OK = _declared_fixture(
    "      # prose-free: " + _SELECT % 'id, "confirm-environment"' + "\n",
    _SELECT % 'id, "confirm-environment"')
FIXTURE_DECLARED_SELECT_BAD_KEY = _declared_fixture(
    "      # prose-free: " + _SELECT % "id, summary" + "\n",
    _SELECT % "id, summary")
FIXTURE_DECLARED_NOT_BORNE = _declared_fixture(
    '      # prose-free: map({id, "confirm-environment"})\n',
    'map({id, "confirm-environment"})',
    program_used='map({id, "confirm-environment", summary})')
FIXTURE_UNDECLARED_PROJECTION = _declared_fixture(
    "", 'map({id, "confirm-environment"})')
# `literal` must reject a write that smuggles a command substitution or a
# shell-computed variable in behind literal-looking text.
FIXTURE_LITERAL_SUBSTITUTION = _declared_fixture(
    '      # prose-free: map({id, "confirm-environment"})\n',
    'map({id, "confirm-environment"})').replace(
    'echo "group=stop-pr-${PR_NUMBER}"',
    'echo "group=$(printf \'%s\' "$result" | jq -r \'.[0].summary\')"')


# Rule (a)'s composite half: a step calling a local composite whose
# action.yml marks an output as free-text is tainted; a sibling composite
# whose outputs carry no such marker is opaque and is not.
FIXTURE_COMPOSITE_PROSE = STAGE_HEAD + """\
  j:
    runs-on: ubuntu-latest
    outputs:
      why: ${{ steps.verdict.outputs.reason }}
    steps:
      - id: verdict
        uses: ./.wing-commander-pipeline/.github/actions/verdict-like
"""
FIXTURE_COMPOSITE_OPAQUE = FIXTURE_COMPOSITE_PROSE.replace(
    "verdict-like", "terse-like")
COMPOSITE_FILES = {
    ".github/actions/verdict-like/action.yml": """\
name: verdict-like
description: fixture
outputs:
  verdict:
    description: healthy | exhausted | failed
    value: ${{ steps.x.outputs.verdict }}
  reason:
    description: Free-text explanation of the verdict.
    value: ${{ steps.x.outputs.reason }}
runs:
  using: composite
  steps:
    - id: x
      shell: bash
      run: echo ok
""",
    ".github/actions/terse-like/action.yml": """\
name: terse-like
description: fixture
outputs:
  reason:
    description: One-sentence reason, set only when refused is "true".
    value: ${{ steps.x.outputs.reason }}
runs:
  using: composite
  steps:
    - id: x
      shell: bash
      run: echo ok
""",
}


# Rule (e): an agent job uploads its transcript; a second job downloads it
# and lifts a value into a job output. `up_with`/`down_with` name the
# artifact, so each fixture varies only how it is named.
def _artifact_fixture(up_with, down_with, download_first=False):
    upload = f"""\
  produce:
    runs-on: ubuntu-latest
    steps:
      - id: agent
        uses: anthropics/claude-code-action@v1
      - id: keep
        uses: actions/upload-artifact@v6
        with:
{up_with}          path: ${{{{ runner.temp }}}}/claude-execution-output.json
"""
    download = f"""\
  consume:
    runs-on: ubuntu-latest
    outputs:
      summary: ${{{{ steps.read.outputs.summary }}}}
    steps:
      - id: fetch
        uses: actions/download-artifact@v7
        with:
{down_with}          path: ${{{{ runner.temp }}}}/out
      - id: read
        run: echo "summary=$(cat "$RUNNER_TEMP/out/summary.txt")" >> "$GITHUB_OUTPUT"
"""
    return STAGE_HEAD + (download + upload if download_first
                         else upload + download)


_UP_MATRIX = "          name: findings-${{ matrix.index }}\n"
FIXTURE_ARTIFACT_LITERAL = _artifact_fixture(
    "          name: findings\n", "          name: findings\n")
FIXTURE_ARTIFACT_EXPR_BOTH = _artifact_fixture(
    _UP_MATRIX, "          name: findings-${{ matrix.index }}\n")
FIXTURE_ARTIFACT_EXPR_DOWNLOAD = _artifact_fixture(
    "          name: findings-3\n",
    "          name: findings-${{ matrix.index }}\n")
FIXTURE_ARTIFACT_EXPR_DISJOINT = _artifact_fixture(
    _UP_MATRIX, "          name: decisions-${{ matrix.index }}\n")
FIXTURE_ARTIFACT_PATTERN = _artifact_fixture(
    _UP_MATRIX, "          pattern: findings-*\n")
# A class, brace set or negation is one wildcard, not literal letters
# (code review of #951); each of these fetches the upload `findings-3`.
FIXTURE_ARTIFACT_GLOBS = [
    _artifact_fixture("          name: findings-3\n",
                      f"          pattern: {pat!r}\n")
    for pat in ("findings-[0-9]", "findings-{3,4}",
                "{findings,decisions}-*", "!decisions",
                "findings-@(3|+(4))", "findings-\\3")]
FIXTURE_ARTIFACT_GLOB_DISJOINT = _artifact_fixture(
    "          name: findings-3\n", "          pattern: 'decisions-[0-9]'\n")
FIXTURE_ARTIFACT_ALL = _artifact_fixture(_UP_MATRIX, "")
FIXTURE_ARTIFACT_IDS = _artifact_fixture(
    _UP_MATRIX, "          artifact-ids: ${{ inputs.ids }}\n")
FIXTURE_ARTIFACT_DOWNLOAD_FIRST = _artifact_fixture(
    "          name: findings\n", "          name: findings\n",
    download_first=True)


def _run_fixture(text, name="fixture.yml", extra_files=None):
    root = tempfile.mkdtemp()
    try:
        wdir = os.path.join(root, ".github", "workflows")
        os.makedirs(wdir)
        with open(os.path.join(wdir, name), "w", encoding="utf-8",
                  newline="\n") as fh:
            fh.write(text)
        for rel, body in (extra_files or {}).items():
            path = os.path.join(root, *rel.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(body)
        return scan(root, exceptions={})
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _subject_mutations():
    """Mutations of the shipped pr-conversation.yml, each of which this
    gate must flag: the gate has to be able to fail its own subject."""
    subject = ".github/workflows/pr-conversation.yml"
    with open(subject, encoding="utf-8") as fh:
        original = fh.read()
    legs_line = "      legs: ${{ steps.confirm.outputs.legs }}\n"
    decl_line = '      # prose-free: map({id, "confirm-environment"})\n'
    for needle in (legs_line, decl_line):
        if original.count(needle) != 1:
            sys.exit(f"::error file={subject}::self-test expected exactly one "
                     f"occurrence of {needle.strip()!r} in the subject; "
                     f"update the self-test alongside the workflow.")
    return original, [
        ("the #287 shape restored: the full classifications JSON lifted "
         "to a job output",
         original.replace(
             legs_line,
             legs_line + "      classifications: ${{ steps.confirm.outputs"
                         ".classifications }}\n")),
        ("the legs projection declared with a prose key",
         original.replace(decl_line, "      # prose-free: map({id, summary})\n")
         .replace("jq -c 'map({id, \"confirm-environment\"})'",
                  "jq -c 'map({id, summary})'")),
        ("the legs declaration removed",
         original.replace(decl_line, "")),
        ("the legs projection widened behind an unchanged declaration",
         original.replace("jq -c 'map({id, \"confirm-environment\"})'",
                          "jq -c 'map({id, \"confirm-environment\", summary})'")),
    ]


LOAD_JSON_OUTPUTS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 "load-json-outputs.sh")


def load_json_outputs_failures(script=LOAD_JSON_OUTPUTS):
    """load-json-outputs.sh, which hands an artifact's values to a job's steps
    in place of a job output: every value arrives whole, no value can write an
    output of its own, and a file it cannot use writes nothing."""
    failures = []

    def load(text):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.json")
            if text is not None:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text)
            got = subprocess.run(["bash", script, path], capture_output=True, text=True)
        out, lines = {}, iter(got.stdout.splitlines())
        for line in lines:
            key, _, delim = line.partition("<<")
            value = []
            for body in lines:
                if body == delim:
                    break
                value.append(body)
            out[key] = "\n".join(value)
        return got.returncode, out

    given = {"plain": "x", "two-lines": "a\nEOF\nother=1\nother<<EOF\nb",
             "no": False, "nothing": None, "list": [1, "a b"], "empty": ""}
    want = dict(given, no="false", nothing="", list='[1,"a b"]')
    if load(json.dumps(given)) != (0, want):
        failures.append(f"load-json-outputs.sh: expected {want!r}, got "
                        f"{load(json.dumps(given))!r}")
    for label, text in (("a missing file", None), ("no JSON", "x"), ("a list", "[1]"),
                        ("an empty object", "{}"), ("a key with a newline", '{"a\\nb": 1}'),
                        ("a key that closes the name", '{"a=b": 1}')):
        rc, out = load(text)
        if rc == 0 or out:
            failures.append(f"load-json-outputs.sh accepted {label}: rc={rc} {out!r}")
    return failures


def self_test():
    failures = load_json_outputs_failures()

    def expect(label, text, flagged, needle=None, extra_files=None):
        found, _ = _run_fixture(text, extra_files=extra_files)
        if flagged and not found:
            failures.append(f"{label}: expected a finding, got none")
        elif not flagged and found:
            failures.append(f"{label}: expected clean, got {found}")
        elif flagged and needle and not any(needle in f for f in found):
            failures.append(f"{label}: finding does not mention {needle!r}: "
                            f"{found}")

    expect("shipped shape (agent -> file -> confirm -> output)",
           FIXTURE_SHIPPED_SHAPE, True, "prose-tainted")
    expect("direct agent-step output", FIXTURE_DIRECT_AGENT, True)
    expect("inputs.body echoed into an output", FIXTURE_INPUT_BODY, True)
    expect("untainted identity output", FIXTURE_UNTAINTED, False)
    expect("declared projection with allowlisted keys, length, literal",
           FIXTURE_DECLARED_OK, False)
    expect("declared projection carrying a prose key",
           FIXTURE_DECLARED_BAD_KEY, True, "PROSE_FREE_KEYS")
    expect("declared projection of the legs one test selects",
           FIXTURE_DECLARED_SELECT_OK, False)
    expect("declared projection of selected legs carrying a prose key",
           FIXTURE_DECLARED_SELECT_BAD_KEY, True, "PROSE_FREE_KEYS")
    expect("declaration the run: text does not bear",
           FIXTURE_DECLARED_NOT_BORNE, True, "does not apply exactly")
    expect("prose-free projection without a declaration",
           FIXTURE_UNDECLARED_PROJECTION, True, "prose-tainted")
    expect("literal declaration hiding a command substitution",
           FIXTURE_LITERAL_SUBSTITUTION, True, "command substitution")
    expect("local composite declaring a free-text output",
           FIXTURE_COMPOSITE_PROSE, True, "prose-tainted",
           extra_files=COMPOSITE_FILES)
    expect("local composite with no free-text output (opaque)",
           FIXTURE_COMPOSITE_OPAQUE, False, extra_files=COMPOSITE_FILES)
    # Rule (e) (code review of #943): an expression-named artifact must
    # not escape taint propagation.
    expect("tainted artifact downloaded by its literal name",
           FIXTURE_ARTIFACT_LITERAL, True, "prose-tainted")
    expect("tainted artifact named by an expression on both sides",
           FIXTURE_ARTIFACT_EXPR_BOTH, True, "prose-tainted")
    expect("expression download name over a literal tainted upload",
           FIXTURE_ARTIFACT_EXPR_DOWNLOAD, True, "prose-tainted")
    expect("expression names whose literal parts cannot meet",
           FIXTURE_ARTIFACT_EXPR_DISJOINT, False)
    expect("download by a pattern: glob over a tainted upload",
           FIXTURE_ARTIFACT_PATTERN, True, "prose-tainted")
    for fixture in FIXTURE_ARTIFACT_GLOBS:
        expect("download by a class/brace/negated pattern: glob",
               fixture, True, "prose-tainted")
    expect("pattern: glob whose literal parts cannot meet the upload",
           FIXTURE_ARTIFACT_GLOB_DISJOINT, False)
    expect("download with no name (every artifact of the run)",
           FIXTURE_ARTIFACT_ALL, True, "prose-tainted")
    expect("download by artifact-ids",
           FIXTURE_ARTIFACT_IDS, True, "prose-tainted")
    expect("download in a job listed before its upload's",
           FIXTURE_ARTIFACT_DOWNLOAD_FIRST, True, "prose-tainted")

    # The gate must be able to fail its own subject.
    original, mutations = _subject_mutations()
    root = tempfile.mkdtemp()
    try:
        wdir = os.path.join(root, ".github", "workflows")
        os.makedirs(wdir)
        target = os.path.join(wdir, "pr-conversation.yml")
        for label, mutated in mutations:
            if mutated == original:
                failures.append(f"subject mutation {label!r} changed "
                                f"nothing — update the self-test")
                continue
            with open(target, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(mutated)
            found, _ = scan(root, exceptions={})
            if not found:
                failures.append(f"MUTATION SURVIVED — {label}: the gate "
                                f"passed a pr-conversation.yml carrying it")
            else:
                print(f"Mutation OK — {label}: caught.")
        with open(target, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(original)
        found, _ = scan(root, exceptions={})
        if found:
            failures.append(f"the shipped pr-conversation.yml is not clean "
                            f"under this gate: {found}")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    # The twin-step check must fail its own subject too: the shipped
    # watchdog.yml is clean, and one edited copy of the load step is not.
    root = tempfile.mkdtemp()
    try:
        rel, name, jobs = TWIN_STEPS[0]
        with open(rel, encoding="utf-8") as fh:
            original = fh.read()
        target = os.path.join(root, rel)
        os.makedirs(os.path.dirname(target))
        marker = "emit class \"$(field '.class // \"\"')\""
        if original.count(marker) != 2:
            failures.append(f"twin-step self-test: expected the load "
                            f"step's class line twice in {rel}, found "
                            f"{original.count(marker)} — update the marker")
        else:
            second = original.rfind(marker)
            mutated = (original[:second]
                       + marker.replace("// \"\"", "// \"unclassified\"")
                       + original[second + len(marker):])
            for label, text, want in (("shipped copies", original, False),
                                      ("one copy edited", mutated, True)):
                with open(target, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text)
                found = twin_step_failures(root, [rel])
                if bool(found) != want:
                    failures.append(f"twin-step self-test ({label}): "
                                    f"expected {'a failure' if want else 'clean'}"
                                    f", got {found!r}")
                else:
                    print(f"Twin steps OK — {label}: "
                          f"{'caught' if want else 'clean'}.")
    finally:
        shutil.rmtree(root, ignore_errors=True)

    for f in failures:
        print(f"::error::self-test: {f}")
    print(f"Gate 49 self-test: 26 fixture(s), {len(mutations)} subject "
          f"mutation(s), 1 twin-step subject; {len(failures)} failure(s).")
    return 1 if failures else 0


def main(argv):
    if "--self-test" in argv:
        return self_test()
    failures, warnings = scan()
    for w in warnings:
        print(f"::warning::{w}")
    for f in failures:
        print(f"::error::{f}")
    print(f"Gate 49: {len(failures)} failure(s), {len(warnings)} registered "
          f"exception(s) still flagged.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
